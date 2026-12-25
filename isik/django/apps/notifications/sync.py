"""
Mirroring the declared kinds into `NoticeKindPolicy` after every migrate - not in a migration, so a
project's migrations stay what `makemigrations` writes. A row is added or brought up to date, never
deleted: a kind no longer declared keeps its row, for the notices written under it, and is retired with
`manage.py notices --retire`.

A kind whose webhook policy moves to `never` keeps every endpoint's subscription to it, inert - fan-out sends
nothing on it - and one moving back off `never` brings them back. Either way, once the mirror commits,
`endpoint_kinds_withdrawn` or `endpoint_kinds_restored` names the endpoints subscribed to it, so a project can
tell their owners.

Staff set a kind's policy on a channel its declaration's `admin_may_set` lists with `set_channel_policy()`, and
clear it with `clear_channel_policy()`. The row's `channels` is always the policy in effect - the declaration's,
with each choice it allows - so whatever reads it follows staff's choices.
"""

from functools import partial

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, transaction

from isik._internal.translation import gettext_lazy
from isik.django.apps.notifications.channels import Channel
from isik.django.apps.notifications.choices import Policy
from isik.django.apps.notifications.kinds import kinds
from isik.django.apps.notifications.signals import endpoint_kinds_restored, endpoint_kinds_withdrawn
from isik.django.apps.notifications.swapping import get_kind_policy_model


AUDIENCE_APP = "isik.django.apps.notifications.audience"


def sent_on_webhook(channels):
    """Whether a kind's mirrored `channels` sends it on the webhook - anything but `never`, there."""
    return channels.get(Channel.WEBHOOK, Policy.NEVER) != Policy.NEVER


def subscribed_endpoints(policy):
    """
    The ids of the endpoints subscribed to the kind `policy` is the row of, as text, in order - read from the
    database the row was.
    """
    if not apps.is_installed(AUDIENCE_APP):
        return []
    from isik.django.apps.notifications.audience.swapping import get_endpoint_kind_model

    rows = get_endpoint_kind_model()._default_manager.using(policy._state.db).filter(kind=policy)
    return sorted({str(endpoint) for endpoint in rows.values_list("endpoint_id", flat=True)})


def _announce(policy, was_sent, using=DEFAULT_DB_ALIAS):
    endpoint_ids = subscribed_endpoints(policy)
    if not endpoint_ids:
        return
    signal = endpoint_kinds_withdrawn if was_sent else endpoint_kinds_restored
    send = partial(signal.send, sender=type(policy), kind=policy.name, endpoint_ids=endpoint_ids)
    transaction.on_commit(send, using=using)


def mirror_kinds(using=DEFAULT_DB_ALIAS, **kwargs):
    """Writes each declared kind's row - each channel's policy, scope, source and variants as declared. Returns them."""
    rows = []
    with transaction.atomic(using=using):
        policies = get_kind_policy_model().objects.using(using)
        stored = {
            name: (channels, chosen)
            for name, channels, chosen in policies.values_list("name", "channels", "admin_channels")
        }
        was_sent = {name: sent_on_webhook(channels) for name, (channels, _chosen) in stored.items()}
        for kind in kinds().values():
            row, _created = policies.update_or_create(
                name=kind.name,
                defaults={
                    "channels": kind.effective_policies(stored.get(kind.name, ({}, {}))[1]),
                    "scope": kind.scope,
                    "source": kind.source,
                    "variants": list(kind.variants),
                },
            )
            if row.name in was_sent and was_sent[row.name] != sent_on_webhook(row.channels):
                _announce(row, was_sent[row.name], using)
            rows.append(row)
    return rows


def allowed_policies(kind, channel):
    """
    The policies staff may set `kind` (a name or its row) to on `channel`, its declared one among them - none for a
    locked channel, or a kind no longer declared.
    """
    declared = kinds().get(str(kind))
    return declared.allowed_policies(channel) if declared is not None else ()


def set_channel_policy(kind, channel, policy):
    """
    Sends `kind` (a name or its row) on `channel` under `policy` - staff's choice, which a migrate keeps. Refuses a
    locked channel (`channel_locked`) and a policy it doesn't allow there (`policy_not_allowed`). Returns the row.
    """
    params = {"kind": str(kind), "channel": channel, "policy": policy}
    allowed = allowed_policies(kind, channel)
    if not allowed:
        raise ValidationError(
            gettext_lazy("Staff can't set %(kind)s's policy on %(channel)s."), code="channel_locked", params=params
        )
    if policy not in allowed:
        raise ValidationError(
            gettext_lazy("%(kind)s can't be sent on %(channel)s under %(policy)s."),
            code="policy_not_allowed",
            params=params,
        )
    return _chosen(kind, lambda chosen: {**chosen, channel: str(Policy(policy))})


def clear_channel_policy(kind, channel):
    """Puts `kind` (a name or its row) back on `channel` under its declared policy. Returns the row."""
    return _chosen(kind, lambda chosen: {key: each for key, each in chosen.items() if key != channel})


def _chosen(kind, change):
    # One write for each change, the row locked from reading it to writing it.
    with transaction.atomic():
        row = get_kind_policy_model().objects.select_for_update().get(name=str(kind))
        chosen = change(row.admin_channels)
        if chosen == row.admin_channels:
            return row
        was_sent = sent_on_webhook(row.channels)
        row.admin_channels = chosen
        declared = kinds().get(row.name)
        if declared is not None:
            row.channels = declared.effective_policies(chosen)
        row.save()
        if was_sent != sent_on_webhook(row.channels):
            _announce(row, was_sent)
    return row
