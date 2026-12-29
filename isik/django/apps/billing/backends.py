"""
What a billing backend is - `BillingBackend`, turning its provider's webhooks into `BillingEvent`s - and the inbound
source the app declares for the configured one, `ISIK['DJANGO']['BILLING']['BACKEND']`: received at `<name>/` under
`inbound_urls()`, each event applied by `operations.apply()`.
"""

from dataclasses import dataclass
from datetime import datetime

from django.db import models

from isik._internal.translation import gettext_lazy
from isik.django.apps.billing import conf
from isik.django.apps.inbound.sources import declare_source, handles


class EventKind(models.TextChoices):
    """What happened to a subscription."""

    STARTED = "started", gettext_lazy("started")
    RENEWED = "renewed", gettext_lazy("renewed")
    CANCELLED = "cancelled", gettext_lazy("cancelled")
    UNCANCELLED = "uncancelled", gettext_lazy("uncancelled")
    BILLING_ISSUE = "billing_issue", gettext_lazy("billing issue")
    EXPIRED = "expired", gettext_lazy("expired")
    REFUNDED = "refunded", gettext_lazy("refunded")
    TRANSFERRED = "transferred", gettext_lazy("transferred")


@dataclass(frozen=True)
class BillingEvent:
    """
    One provider event, as the billing app applies it. `holder_ids` are whoever it's about, by every id the provider
    knows them by, the likeliest first; one naming no holder names nobody. A transfer's `transferred_from` and
    `transferred_to` are such ids too, and its `reference`, where given, the one subscription it moves. `at` is None
    where the provider didn't say when it happened - it's then the time it was received. `store` is the store that
    sold it, as the provider names it.
    """

    kind: EventKind
    at: datetime | None
    reference: str = ""
    holder_ids: tuple = ()
    product: str = ""
    entitlements: tuple = ()
    expires_at: datetime | None = None
    in_trial: bool = False
    transferred_from: tuple = ()
    transferred_to: tuple = ()
    store: str = ""


class BillingBackend:
    """
    A provider's webhooks, read: `name` - the inbound source's, and the grants' source, one of GRANT_SOURCES - and
    how a request is verified and its event identified, as `declare_source()` takes them. `event(payload)` is the
    `BillingEvent` a payload is, or None for one the app has nothing to do with. `period(event)` is the period a
    subscription is shown with - PERIODS' for its product.
    """

    name = None

    def verifier(self):
        raise NotImplementedError

    def event_id(self, request, payload):
        raise NotImplementedError

    def event_type(self, request, payload):
        raise NotImplementedError

    def event(self, payload):
        raise NotImplementedError

    def period(self, event):
        return conf.setting("PERIODS").get(event.product, "")


def declare_backend_source():
    """Declares the BACKEND's inbound source and its handler - where one is set. Returns the backend, or None."""
    backend_class = conf.backend()
    if not (isinstance(backend_class, type) and issubclass(backend_class, BillingBackend)):
        # isik.E035 says what's wrong with it.
        return None
    backend = backend_class()
    declare_source(backend.name, verifier=backend.verifier(), event_id=backend.event_id, event_type=backend.event_type)

    @handles(backend.name)
    def apply_event(inbound):
        from isik.django.apps.billing.operations import apply

        event = backend.event(inbound.payload)
        if event is not None:
            apply(event, source=backend.name, received_at=inbound.received_at)

    return backend
