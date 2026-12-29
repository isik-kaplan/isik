"""
RevenueCat's webhooks as billing events - `RevenueCat`, a `BillingBackend`:

    ISIK['DJANGO']['BILLING'] = {
        "BACKEND": "isik.django.apps.billing.revenuecat.RevenueCat",
        "OPTIONS": {"SECRETS": [env("REVENUECAT_WEBHOOK_SECRET")]},
        ...
    }

The app signs into RevenueCat with the holder's key as its app user id, so an event's `app_user_id`,
`original_app_user_id` and `aliases` name the holder; its anonymous ids name nobody. SECRETS are the Authorization
header values set in RevenueCat's dashboard - more than one while one is rotated out - read per request.
"""

from datetime import UTC, datetime

from isik.django.apps.billing import conf
from isik.django.apps.billing.backends import BillingBackend, BillingEvent, EventKind
from isik.django.apps.inbound.sources import SharedSecret


# RevenueCat's event types, by what happened; a refund is a CANCELLATION its customer support made.
KINDS = {
    "INITIAL_PURCHASE": EventKind.STARTED,
    "RENEWAL": EventKind.RENEWED,
    "PRODUCT_CHANGE": EventKind.RENEWED,
    "SUBSCRIPTION_EXTENDED": EventKind.RENEWED,
    "CANCELLATION": EventKind.CANCELLED,
    "UNCANCELLATION": EventKind.UNCANCELLED,
    "BILLING_ISSUE": EventKind.BILLING_ISSUE,
    "EXPIRATION": EventKind.EXPIRED,
    "TRANSFER": EventKind.TRANSFERRED,
}
REFUNDED_BY = "CUSTOMER_SUPPORT"


def _moment(milliseconds):
    return None if milliseconds is None else datetime.fromtimestamp(milliseconds / 1000, tz=UTC)


class RevenueCat(BillingBackend):
    name = "revenuecat"

    def verifier(self):
        return SharedSecret(header="Authorization", secrets=lambda request: conf.setting("OPTIONS").get("SECRETS", []))

    def event_id(self, request, payload):
        return payload["event"]["id"]

    def event_type(self, request, payload):
        return payload["event"]["type"]

    def event(self, payload):
        event = payload["event"]
        kind = KINDS.get(event["type"])
        if kind is None:
            return None
        if kind == EventKind.CANCELLED and event.get("cancel_reason") == REFUNDED_BY:
            kind = EventKind.REFUNDED
        return BillingEvent(
            kind=kind,
            at=_moment(event.get("event_timestamp_ms")),
            reference=event.get("original_transaction_id") or "",
            holder_ids=(event.get("app_user_id"), event.get("original_app_user_id"), *(event.get("aliases") or ())),
            product=event.get("product_id") or "",
            entitlements=tuple(event.get("entitlement_ids") or ()),
            expires_at=_moment(event.get("expiration_at_ms")),
            in_trial=event.get("period_type") == "TRIAL",
            transferred_from=tuple(event.get("transferred_from") or ()),
            transferred_to=tuple(event.get("transferred_to") or ()),
            store=event.get("store") or "",
        )
