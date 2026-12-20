"""
Applying a store's events - `apply()` - and what a delete-account warning reads, `has_renewing_subscription()`.

Each event settles the holder's grants of the features its entitlements map to (`ENTITLEMENTS`), under the
subscription's reference, until the store's expiry plus `LEEWAY` - revoking the mapped features it no longer
entitles - and writes the subscription as it now stands. Expiry and refund revoke them; a transfer moves them to the
receiving holder. Events arrive late and out of order: one older than the last applied to its subscription changes
nothing.
"""

from django.db import transaction
from django.utils import timezone

from isik.django.apps.billing import conf
from isik.django.apps.billing.backends import EventKind
from isik.django.apps.billing.swapping import get_subscription_model
from isik.django.apps.features.bases import GrantStatus
from isik.django.apps.features.operations import revoke, settle
from isik.django.apps.features.swapping import get_grant_model, get_holder_model


# Kinds leaving the features in force until the store's expiry - a cancelled one runs to its end.
GRANTING = (EventKind.STARTED, EventKind.RENEWED, EventKind.UNCANCELLED, EventKind.CANCELLED, EventKind.BILLING_ISSUE)
# Kinds after which the store renews it.
RENEWING = (EventKind.STARTED, EventKind.RENEWED, EventKind.UNCANCELLED, EventKind.BILLING_ISSUE)


def apply(event, *, source):
    """
    Applies `event`, a `BillingEvent`, its grants from `source` - the backend's name. Returns whether it changed
    anything: not for an event older than its subscription's last, nor one naming no holder.
    """
    with transaction.atomic():
        if event.kind == EventKind.TRANSFERRED:
            return _transfer(event, source)
        subscriptions = get_subscription_model()._default_manager.select_for_update()
        subscription = subscriptions.filter(reference=event.reference).first()
        if subscription is not None and event.at < subscription.last_event_at:
            return False
        # Only a transfer moves a subscription to another holder.
        holder = subscription.holder if subscription is not None else _holder(event.holder_ids)
        if holder is None:
            return False
        entitled = {conf.setting("ENTITLEMENTS").get(name) for name in event.entitlements}
        ends = event.expires_at and event.expires_at + conf.setting("LEEWAY")
        for feature in set(conf.setting("ENTITLEMENTS").values()):
            if event.kind in GRANTING and feature in entitled:
                settle(holder, feature, source=source, reference=event.reference, expires_at=ends)
            else:
                revoke(holder, feature, source=source, reference=event.reference)
        get_subscription_model()._default_manager.update_or_create(
            reference=event.reference,
            defaults={
                "holder": holder,
                "product": event.product,
                "period": conf.setting("PERIODS").get(event.product, ""),
                "renews": event.kind in RENEWING,
                "in_trial": event.in_trial,
                "billing_issue": event.kind == EventKind.BILLING_ISSUE,
                "expires_at": event.expires_at,
                "last_event_at": event.at,
            },
        )
    return True


def _holders(ids):
    """The holders `ids` name, in their order - an id that can't be a holder's key names nobody."""
    model = get_holder_model()
    keys = []
    for each in ids:
        try:
            keys.append(model._meta.pk.to_python(each))
        except Exception:  # noqa: BLE001, S112 - a provider's anonymous ids aren't ours, and name nobody.
            continue
    found = {holder.pk: holder for holder in model._default_manager.filter(pk__in=keys)}
    return [found[key] for key in keys if key in found]


def _holder(ids):
    return next(iter(_holders(ids)), None)


def _transfer(event, source):
    """Moves the subscriptions of the holders `transferred_from` names - or the one `reference` names - and their
    grants, to the first holder `transferred_to` names; with none, their grants are revoked and they're deleted."""
    receiver = _holder(event.transferred_to)
    subscriptions = (
        get_subscription_model()
        ._default_manager.select_for_update()
        .filter(holder__in=_holders(event.transferred_from), last_event_at__lte=event.at)
    )
    if event.reference:
        subscriptions = subscriptions.filter(reference=event.reference)
    moved = False
    for subscription in subscriptions:
        grants = get_grant_model()._default_manager.filter(
            holder=subscription.holder_id, source=source, reference=subscription.reference, status=GrantStatus.ACTIVE
        )
        for name, expires_at in grants.values_list("feature__name", "expires_at"):
            revoke(subscription.holder, name, source=source, reference=subscription.reference)
            if receiver is not None:
                settle(receiver, name, source=source, reference=subscription.reference, expires_at=expires_at)
        if receiver is None:
            subscription.delete()
        else:
            subscription.holder, subscription.last_event_at = receiver, event.at
            subscription.save()
        moved = True
    return moved


def has_renewing_subscription(holder):
    """Whether `holder` has a store subscription that renews and hasn't ended - one a deleted account keeps billing."""
    return (
        get_subscription_model()
        ._default_manager.filter(holder=holder, renews=True, expires_at__gt=timezone.now())
        .exists()
    )
