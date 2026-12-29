"""
Applying a store's events - `apply()` - and what a delete-account warning reads, `has_renewing_subscription()`.

Each event settles the holder's grants of the features its entitlements map to (`ENTITLEMENTS`) - or, naming none,
its product does (`PRODUCTS`) - under the subscription's reference, until the store's expiry plus `LEEWAY` - revoking
the mapped features it no longer entitles - and writes the subscription as it now stands. Expiry and refund revoke
them, as does a granting event arriving once that end has passed; a transfer moves them to the receiving holder.
Events arrive late and out of order: one older than the last applied to its subscription changes nothing.
"""

from dataclasses import replace

from django.core.exceptions import MultipleObjectsReturned, ObjectDoesNotExist
from django.db import transaction
from django.utils import timezone

from isik._internal.translation import gettext as _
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


def apply(event, *, source, received_at=None):
    """
    Applies `event`, a `BillingEvent`, its grants from `source` - the backend's name - `at` `received_at` where it
    doesn't say when it happened. Returns the subscription as it now stands, or None where nothing changed: for an
    event older than its subscription's last, one naming no holder, or one naming neither a reference nor a product
    whose holder hasn't exactly one subscription. A transfer returns the subscriptions it moved.
    """
    if event.at is None:
        if received_at is None:
            raise ValueError(_("A billing event that doesn't say when it happened needs the time it was received."))
        event = replace(event, at=received_at)
    with transaction.atomic():
        if event.kind == EventKind.TRANSFERRED:
            return _transfer(event, source)
        subscriptions = get_subscription_model()._default_manager.select_for_update()
        if event.reference:
            subscription = subscriptions.filter(reference=event.reference).first()
            # Only a transfer moves a subscription to another holder.
            holder = subscription.holder if subscription is not None else _holder(event.holder_ids)
            reference = event.reference
        else:
            holder = _holder(event.holder_ids)
            subscription, reference = _unreferenced(subscriptions, holder, event.product)
        if holder is None or reference is None:
            return None
        if subscription is not None and event.at < subscription.last_event_at:
            return None
        if subscription is not None and not event.product:
            # Naming none, it's about the product it's kept for - its period and its PRODUCTS features.
            event = replace(event, product=subscription.product)
        ends = event.expires_at and event.expires_at + conf.setting("LEEWAY")
        # A granting event told once its grants would have ended is an expiry.
        granting = event.kind in GRANTING and (ends is None or ends > timezone.now())
        entitled = _entitled(event)
        for feature in _features():
            if granting and feature in entitled:
                settle(holder, feature, source=source, reference=reference, expires_at=ends)
            else:
                revoke(holder, feature, source=source, reference=reference)
        defaults = {
            "holder": holder,
            "product": event.product,
            "period": conf.backend()().period(event),
            "renews": granting and event.kind in RENEWING,
            "in_trial": event.in_trial,
            "billing_issue": granting and event.kind == EventKind.BILLING_ISSUE,
            "expires_at": event.expires_at,
            "last_event_at": event.at,
        }
        if event.store:
            defaults["store"] = event.store
        subscription, _created = get_subscription_model()._default_manager.update_or_create(
            reference=reference, defaults=defaults
        )
    return subscription


def _unreferenced(subscriptions, holder, product):
    """The subscription an event naming no reference is about, and its reference: the holder's one of `product` -
    a new one's reference `"<holder's key>:<product>"` - or, naming no product, the holder's only one. (None, None)
    where there's no telling."""
    if holder is None:
        return None, None
    if product:
        subscriptions = subscriptions.filter(holder=holder, product=product)
    else:
        subscriptions = subscriptions.filter(holder=holder)
    try:
        found = subscriptions.get()
    except ObjectDoesNotExist:
        return None, f"{holder.pk}:{product}" if product else None
    except MultipleObjectsReturned:
        return None, None
    return found, found.reference


def _entitled(event):
    """The features `event` grants: its entitlements' - or, naming none, its product's."""
    if event.entitlements:
        return {conf.setting("ENTITLEMENTS").get(name) for name in event.entitlements}
    return set(conf.setting("PRODUCTS").get(event.product, ()))


def _features():
    """Every feature the billing app grants - and so revokes where an event no longer entitles it."""
    products = conf.setting("PRODUCTS").values()
    return set(conf.setting("ENTITLEMENTS").values()).union(*products)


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
    grants, to the first holder `transferred_to` names; with none, their grants are revoked and they're deleted. Returns
    those it moved."""
    receiver = _holder(event.transferred_to)
    subscriptions = (
        get_subscription_model()
        ._default_manager.select_for_update()
        .filter(holder__in=_holders(event.transferred_from), last_event_at__lte=event.at)
    )
    if event.reference:
        subscriptions = subscriptions.filter(reference=event.reference)
    moved = []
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
        moved.append(subscription)
    return moved


def has_renewing_subscription(holder):
    """Whether `holder` has a store subscription that renews and hasn't ended - one a deleted account keeps billing."""
    return (
        get_subscription_model()
        ._default_manager.filter(holder=holder, renews=True, expires_at__gt=timezone.now())
        .exists()
    )
