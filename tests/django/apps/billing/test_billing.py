"""Store subscriptions as feature grants: RevenueCat's events received, applied in order, and shown."""

from datetime import UTC, datetime, timedelta

import pytest
from django.test import RequestFactory
from django.utils import timezone

from isik.django.apps.billing import operations, swapping
from isik.django.apps.billing.backends import BillingBackend, BillingEvent, EventKind, declare_backend_source
from isik.django.apps.billing.operations import apply, has_renewing_subscription
from isik.django.apps.billing.revenuecat import RevenueCat
from isik.django.apps.features.models import FeatureGrant
from isik.django.apps.features.operations import grant
from isik.django.apps.features.resolution import forget, has_feature
from isik.django.apps.inbound import sources
from isik.django.apps.inbound.models import InboundEvent
from isik.django.apps.inbound.sources import Unverified
from isik.django.conf import SWAPPABLE_SETTINGS, isik_areas
from tests.testapp.models import Subscription


pytestmark = pytest.mark.django_db

DAY = timedelta(days=1)


def grants(holder, status="active"):
    return list(
        FeatureGrant.objects.filter(holder=holder, status=status)
        .order_by("feature__name", "created_at")
        .values_list("feature__name", "source", "reference", "expires_at")
    )


def shown(reference="sub-1"):
    subscription = Subscription.objects.get(reference=reference)
    return {
        "holder": subscription.holder_id,
        "product": subscription.product,
        "store": subscription.store,
        "period": subscription.period,
        "renews": subscription.renews,
        "in_trial": subscription.in_trial,
        "billing_issue": subscription.billing_issue,
        "expires_at": subscription.expires_at,
        "last_event_at": subscription.last_event_at,
    }


class TestReceiving:
    def test_a_request_without_the_secret_is_refused(self, store):
        assert store("INITIAL_PURCHASE", secret="guess").status_code == 401
        assert not InboundEvent.objects.exists()

    def test_a_resend_is_applied_once(self, store, alice):
        for _ in range(2):
            assert store("INITIAL_PURCHASE", event_id="evt-1").status_code < 300

        assert InboundEvent.objects.count() == 1
        assert len(grants(alice)) == 1

    def test_an_event_billing_has_nothing_to_do_with_changes_nothing(self, store, alice):
        store("TEST")
        store("NON_RENEWING_PURCHASE")

        assert InboundEvent.objects.filter(state="processed").count() == 2
        assert grants(alice) == []
        assert not Subscription.objects.exists()


class TestApplying:
    def test_a_purchase_grants_its_entitlements_features_until_its_expiry_and_the_leeway(self, store, alice, now):
        store("INITIAL_PURCHASE", entitlement_ids=["pro", "early", "unmapped"])

        ends = now + 30 * DAY + DAY
        assert grants(alice) == [("beta", "revenuecat", "sub-1", ends), ("webhooks", "revenuecat", "sub-1", ends)]
        assert shown() == {
            "holder": alice.pk,
            "product": "acme_monthly",
            "store": "",
            "period": "monthly",
            "renews": True,
            "in_trial": False,
            "billing_issue": False,
            "expires_at": now + 30 * DAY,
            "last_event_at": now,
        }
        assert str(Subscription.objects.get()) == "sub-1"

    def test_a_trial_and_a_product_of_no_period(self, store, now):
        store("INITIAL_PURCHASE", period_type="TRIAL", product_id="acme_weekly")

        assert (shown()["in_trial"], shown()["period"]) == (True, "")

    def test_a_renewal_moves_the_grants_end(self, store, alice, now):
        store("INITIAL_PURCHASE")
        store("RENEWAL", at=30 * DAY, ends=60 * DAY, product_id="acme_yearly")

        assert grants(alice) == [("webhooks", "revenuecat", "sub-1", now + 61 * DAY)]
        assert grants(alice, "revoked") == [("webhooks", "revenuecat", "sub-1", now + 31 * DAY)]
        assert (shown()["period"], shown()["expires_at"]) == ("yearly", now + 60 * DAY)

    def test_a_cancelled_subscription_runs_to_its_end_and_renews_no_more(self, store, alice, now):
        store("INITIAL_PURCHASE")
        store("CANCELLATION", at=DAY)

        assert has_feature(alice, "webhooks")
        assert shown()["renews"] is False
        store("UNCANCELLATION", at=2 * DAY)
        assert shown()["renews"] is True

    def test_a_billing_issue_keeps_it_until_the_stores_grace_ends(self, store, alice, now):
        store("INITIAL_PURCHASE")
        store("BILLING_ISSUE", at=30 * DAY, ends=46 * DAY)

        assert grants(alice) == [("webhooks", "revenuecat", "sub-1", now + 47 * DAY)]
        assert (shown()["billing_issue"], shown()["renews"]) == (True, True)
        store("RENEWAL", at=31 * DAY, ends=61 * DAY)
        assert shown()["billing_issue"] is False

    @pytest.mark.parametrize(
        ("event_type", "fields"),
        [("EXPIRATION", {}), ("CANCELLATION", {"cancel_reason": "CUSTOMER_SUPPORT"})],
        ids=["expired", "refunded"],
    )
    def test_an_end_revokes_only_its_own_grants(self, store, alice, event_type, fields):
        grant(alice, "webhooks", source="manual")
        grant(alice, "webhooks", source="trial", reference="sub-1")
        grant(alice, "webhooks", source="revenuecat", reference="sub-2")
        store("INITIAL_PURCHASE")
        store(event_type, at=DAY, ends=DAY, **fields)

        assert grants(alice) == [
            ("webhooks", "manual", "", None),
            ("webhooks", "trial", "sub-1", None),
            ("webhooks", "revenuecat", "sub-2", None),
        ]
        assert grants(alice, "revoked")[0][1:3] == ("revenuecat", "sub-1")
        assert shown()["renews"] is False

    def test_a_product_change_revokes_what_it_no_longer_entitles(self, store, alice, now):
        store("INITIAL_PURCHASE", entitlement_ids=["pro", "early"])
        store("PRODUCT_CHANGE", at=DAY, entitlement_ids=["early"])

        assert [name for name, *_ in grants(alice)] == ["beta"]

    def test_an_event_older_than_the_last_applied_changes_nothing(self, store, alice, now):
        store("INITIAL_PURCHASE", at=DAY)
        store("EXPIRATION", at=timedelta(0))

        assert has_feature(alice, "webhooks")
        assert shown()["last_event_at"] == now + DAY

    def test_apply_returns_the_subscription_it_changed(self, alice, now):
        event = BillingEvent(kind=EventKind.STARTED, at=now, reference="sub-1", holder_ids=(str(alice.pk),))
        assert apply(event, source="revenuecat") == Subscription.objects.get()
        # One at the same moment as the last is applied; one before it isn't.
        assert apply(event, source="revenuecat").reference == "sub-1"
        earlier = BillingEvent(kind=EventKind.EXPIRED, at=now - DAY, reference="sub-1")
        assert apply(earlier, source="revenuecat") is None
        nobody = BillingEvent(kind=EventKind.STARTED, at=now, reference="sub-2", holder_ids=("$RCAnonymousID:1",))
        assert apply(nobody, source="revenuecat") is None

    def test_without_periods_none_is_shown(self, store, settings):
        billing = dict(isik_areas(settings).BILLING)
        del billing["PERIODS"]
        isik_areas(settings).BILLING = billing
        store("INITIAL_PURCHASE")

        assert shown()["period"] == ""

    def test_its_holder_by_any_id_and_an_anonymous_one_names_nobody(self, store, alice):
        anonymous = "$RCAnonymousID:8b7f"
        store("INITIAL_PURCHASE", app_user_id=anonymous, original_app_user_id=anonymous, aliases=[anonymous])
        assert not Subscription.objects.exists()

        store("INITIAL_PURCHASE", app_user_id=anonymous, original_app_user_id=None, aliases=[str(alice.pk)])
        assert shown()["holder"] == alice.pk

    def test_once_written_only_a_transfer_moves_it(self, store, alice, bob):
        store("INITIAL_PURCHASE")
        store("RENEWAL", at=DAY, app_user_id=str(bob.pk), original_app_user_id=str(bob.pk), aliases=[])

        assert shown()["holder"] == alice.pk
        assert grants(bob) == []

    def test_a_purchase_for_life_never_ends(self, store, alice):
        store("INITIAL_PURCHASE", ends=None)

        assert grants(alice)[0][3] is None
        assert shown()["expires_at"] is None


class TestAnEventNamingNoReference:
    def event(self, holder, **fields):
        return BillingEvent(
            **{
                "kind": EventKind.STARTED,
                "at": timezone.now(),
                "holder_ids": (str(holder.pk),),
                "entitlements": ("pro",),
            }
            | fields
        )

    def test_is_the_holders_subscription_to_its_product(self, store, alice):
        store("INITIAL_PURCHASE")
        store("INITIAL_PURCHASE", original_transaction_id="sub-2", product_id="acme_yearly")

        subscription = apply(self.event(alice, kind=EventKind.CANCELLED, product="acme_yearly"), source="revenuecat")

        assert subscription.reference == "sub-2"
        assert (shown("sub-1")["renews"], shown("sub-2")["renews"]) == (True, False)

    def test_one_never_seen_is_keyed_by_its_holder_and_product(self, alice):
        subscription = apply(self.event(alice, product="acme_monthly"), source="revenuecat")

        assert subscription.reference == f"{alice.pk}:acme_monthly"
        assert grants(alice)[0][:3] == ("webhooks", "revenuecat", f"{alice.pk}:acme_monthly")
        assert apply(self.event(alice, product="acme_monthly"), source="revenuecat") == subscription

    def test_nor_a_product_is_the_holders_only_subscription(self, store, alice, bob):
        store("INITIAL_PURCHASE")
        Subscription.objects.create(
            holder=bob,
            reference="",
            product="acme_monthly",
            renews=True,
            in_trial=False,
            billing_issue=False,
            last_event_at=timezone.now(),
        )

        assert apply(self.event(alice, kind=EventKind.CANCELLED), source="revenuecat").reference == "sub-1"
        assert shown()["renews"] is False

    @pytest.mark.parametrize("reference", ["sub-1", ""])
    def test_nor_a_product_keeps_the_products_period_and_features(self, store, alice, now, reference):
        store("INITIAL_PURCHASE", product_id="acme_lifetime", entitlement_ids=[])

        apply(self.event(alice, kind=EventKind.CANCELLED, reference=reference, entitlements=()), source="revenuecat")

        assert (shown()["product"], shown()["renews"]) == ("acme_lifetime", False)
        assert [name for name, *_ in grants(alice)] == ["long_lived_tokens", "webhooks"]

    def test_nor_a_product_keeps_the_period(self, store, alice):
        store("INITIAL_PURCHASE")

        apply(self.event(alice, kind=EventKind.CANCELLED), source="revenuecat")

        assert (shown()["product"], shown()["period"]) == ("acme_monthly", "monthly")

    @pytest.mark.parametrize("subscriptions", [0, 2])
    def test_nor_a_product_with_other_than_one_changes_nothing(self, store, alice, subscriptions):
        for each in range(subscriptions):
            store("INITIAL_PURCHASE", original_transaction_id=f"sub-{each}")

        assert apply(self.event(alice, kind=EventKind.EXPIRED), source="revenuecat") is None
        assert Subscription.objects.count() == subscriptions
        assert len(grants(alice)) == subscriptions

    def test_several_of_its_product_change_nothing(self, store, alice):
        store("INITIAL_PURCHASE")
        store("INITIAL_PURCHASE", original_transaction_id="sub-2")

        assert apply(self.event(alice, kind=EventKind.EXPIRED, product="acme_monthly"), source="revenuecat") is None
        assert len(grants(alice)) == 2

    def test_naming_nobody_changes_nothing(self):
        event = BillingEvent(kind=EventKind.STARTED, at=timezone.now(), holder_ids=("$RCAnonymousID:1",))

        assert apply(event, source="revenuecat") is None
        assert not Subscription.objects.exists()

    def test_an_empty_reference_is_never_looked_up(self, alice, bob):
        Subscription.objects.create(
            holder=bob,
            reference="",
            product="acme_monthly",
            renews=True,
            in_trial=False,
            billing_issue=False,
            last_event_at=timezone.now(),
        )

        subscription = apply(self.event(alice, product="acme_monthly"), source="revenuecat")

        assert (subscription.holder, subscription.reference) == (alice, f"{alice.pk}:acme_monthly")
        assert Subscription.objects.get(reference="").holder == bob


class TestWhenItHappened:
    def test_an_event_not_saying_is_at_its_receipt(self, alice, now):
        event = BillingEvent(kind=EventKind.STARTED, at=None, reference="sub-1", holder_ids=(str(alice.pk),))

        assert apply(event, source="revenuecat", received_at=now).last_event_at == now

    def test_received_at_is_only_for_one_not_saying(self, alice, now):
        event = BillingEvent(kind=EventKind.STARTED, at=now, reference="sub-1", holder_ids=(str(alice.pk),))

        assert apply(event, source="revenuecat", received_at=now - DAY).last_event_at == now

    def test_neither_is_refused(self, alice):
        event = BillingEvent(kind=EventKind.STARTED, at=None, reference="sub-1", holder_ids=(str(alice.pk),))

        with pytest.raises(ValueError, match="^A billing event that doesn't say when it happened needs the time"):
            apply(event, source="revenuecat")

    def test_revenuecats_without_a_stamp_takes_the_inbound_events(self, store, alice):
        store("INITIAL_PURCHASE", event_timestamp_ms=None)

        assert shown()["last_event_at"] == InboundEvent.objects.get().received_at
        assert has_feature(alice, "webhooks")

    def test_a_transfer_not_saying_is_at_its_receipt(self, store, alice, bob, now):
        store("INITIAL_PURCHASE")
        event = BillingEvent(
            kind=EventKind.TRANSFERRED, at=None, transferred_from=(str(alice.pk),), transferred_to=(str(bob.pk),)
        )

        (moved,) = apply(event, source="revenuecat", received_at=now + DAY)
        assert moved.last_event_at == now + DAY


class TestArrivingLate:
    @pytest.mark.parametrize("event_type", ["INITIAL_PURCHASE", "RENEWAL", "CANCELLATION", "BILLING_ISSUE"])
    def test_a_granting_event_past_its_end_and_the_leeway_is_an_expiry(self, store, alice, event_type):
        grant(alice, "webhooks", source="revenuecat", reference="sub-1")
        store(event_type, ends=-DAY)

        assert grants(alice) == []
        assert (shown()["renews"], shown()["billing_issue"]) == (False, False)

    @pytest.mark.parametrize(("past", "granted"), [(timedelta(0), []), (timedelta(microseconds=-1), ["webhooks"])])
    def test_its_end_is_the_moment_its_grants_would_end(self, alice, now, monkeypatch, past, granted):
        monkeypatch.setattr(operations.timezone, "now", lambda: now)
        event = BillingEvent(
            kind=EventKind.RENEWED,
            at=now,
            reference="sub-1",
            holder_ids=(str(alice.pk),),
            entitlements=("pro",),
            expires_at=now - DAY - past,
        )

        subscription = apply(event, source="revenuecat")

        assert [name for name, *_ in grants(alice)] == granted
        assert subscription.renews is bool(granted)

    def test_one_within_the_leeway_grants(self, store, alice, now):
        store("RENEWAL", ends=-DAY + timedelta(minutes=5))

        assert grants(alice) == [("webhooks", "revenuecat", "sub-1", now + timedelta(minutes=5))]
        assert shown()["renews"] is True


class TestTheStore:
    def test_is_the_events(self, store):
        store("INITIAL_PURCHASE", store="PLAY_STORE")

        assert shown()["store"] == "PLAY_STORE"

    def test_an_event_naming_none_keeps_it(self, store):
        store("INITIAL_PURCHASE", store="APP_STORE")
        store("RENEWAL", at=DAY)
        store("CANCELLATION", at=2 * DAY, store="")

        assert shown()["store"] == "APP_STORE"


class TestAProductsFeatures:
    def test_an_event_naming_no_entitlements_grants_its_products(self, store, alice, now):
        store("INITIAL_PURCHASE", product_id="acme_lifetime", entitlement_ids=[], ends=None)

        assert grants(alice) == [
            ("long_lived_tokens", "revenuecat", "sub-1", None),
            ("webhooks", "revenuecat", "sub-1", None),
        ]

    def test_entitlements_named_are_the_ones_granted(self, store, alice):
        store("INITIAL_PURCHASE", product_id="acme_lifetime", entitlement_ids=["early"])

        assert [name for name, *_ in grants(alice)] == ["beta"]

    def test_a_products_feature_is_revoked_once_not_entitled(self, store, alice):
        store("INITIAL_PURCHASE", product_id="acme_lifetime", entitlement_ids=[])
        store("PRODUCT_CHANGE", at=DAY, product_id="acme_monthly", entitlement_ids=[])

        assert grants(alice) == []
        assert [name for name, *_ in grants(alice, "revoked")] == ["long_lived_tokens", "webhooks"]

    def test_without_products_nothing_else_is_granted(self, store, alice, settings):
        billing = dict(isik_areas(settings).BILLING)
        del billing["PRODUCTS"]
        isik_areas(settings).BILLING = billing
        store("INITIAL_PURCHASE", product_id="acme_lifetime", entitlement_ids=[])

        assert grants(alice) == []
        assert shown()["product"] == "acme_lifetime"


class TestThePeriod:
    def test_is_the_backends(self, store, settings):
        class Weekly(RevenueCat):
            def period(self, event):
                return f"weekly {event.product}"

        isik_areas(settings).BILLING = {**isik_areas(settings).BILLING, "BACKEND": Weekly}
        store("INITIAL_PURCHASE")

        assert shown()["period"] == "weekly acme_monthly"


class TestTransferring:
    def test_the_subscription_and_its_grants_move(self, store, alice, bob, carol, now):
        store("INITIAL_PURCHASE", ends=20 * DAY)
        store("RENEWAL", at=DAY)
        store(
            "INITIAL_PURCHASE",
            original_transaction_id="sub-3",
            app_user_id=str(carol.pk),
            original_app_user_id=None,
            aliases=[],
        )
        # Beside its own: alice's from another source under its reference, or under another reference, and
        # another holder's under it.
        grant(alice, "webhooks", source="trial", reference="sub-1")
        grant(alice, "webhooks", source="revenuecat", reference="sub-9")
        grant(carol, "beta", source="revenuecat", reference="sub-1")
        store(
            "TRANSFER",
            at=2 * DAY,
            original_transaction_id=None,
            transferred_from=[str(alice.pk)],
            transferred_to=[str(bob.pk)],
        )

        forget(alice)
        assert grants(alice) == [("webhooks", "trial", "sub-1", None), ("webhooks", "revenuecat", "sub-9", None)]
        assert grants(bob) == [("webhooks", "revenuecat", "sub-1", now + 31 * DAY)]
        assert grants(bob, "revoked") == []
        assert (shown()["holder"], shown()["last_event_at"]) == (bob.pk, now + 2 * DAY)
        assert shown("sub-3")["holder"] == carol.pk

    def test_to_nobody_ours_it_ends(self, store, alice):
        store("INITIAL_PURCHASE")
        store("TRANSFER", at=DAY, transferred_from=[str(alice.pk)], transferred_to=["$RCAnonymousID:1"])

        assert grants(alice) == []
        assert not Subscription.objects.exists()

    def test_one_older_than_the_last_event_moves_nothing(self, store, alice, bob):
        store("INITIAL_PURCHASE", at=DAY)
        store("TRANSFER", transferred_from=[str(alice.pk)], transferred_to=[str(bob.pk)])

        assert shown()["holder"] == alice.pk

    def test_one_naming_a_subscription_moves_only_it(self, store, alice, bob):
        store("INITIAL_PURCHASE")
        store("INITIAL_PURCHASE", original_transaction_id="sub-2")
        store(
            "TRANSFER",
            at=DAY,
            original_transaction_id="sub-2",
            transferred_from=[str(alice.pk)],
            transferred_to=[str(bob.pk)],
        )

        assert (shown("sub-1")["holder"], shown("sub-2")["holder"]) == (alice.pk, bob.pk)
        assert [reference for _, _, reference, _ in grants(alice)] == ["sub-1"]

    def test_apply_returns_the_subscriptions_it_moved(self, store, alice, bob, now):
        event = BillingEvent(
            kind=EventKind.TRANSFERRED, at=now, transferred_from=(str(alice.pk),), transferred_to=(str(bob.pk),)
        )
        assert apply(event, source="revenuecat") == []
        store("INITIAL_PURCHASE")
        assert apply(event, source="revenuecat") == [Subscription.objects.get()]


class TestARenewingSubscription:
    def test_renews_and_hasnt_ended(self, store, alice, bob):
        assert has_renewing_subscription(alice) is False
        store("INITIAL_PURCHASE")
        assert has_renewing_subscription(alice) is True
        assert has_renewing_subscription(bob) is False
        store("CANCELLATION", at=DAY)
        assert has_renewing_subscription(alice) is False

    def test_one_past_its_end_doesnt(self, alice):
        # Renewing as the store last said, its end passed since - the renewal it promised never told.
        ended = timezone.now() - timedelta(seconds=1)
        Subscription.objects.create(
            holder=alice,
            reference="sub-1",
            product="acme_monthly",
            renews=True,
            in_trial=False,
            billing_issue=False,
            expires_at=ended,
            last_event_at=ended - DAY,
        )

        assert has_renewing_subscription(alice) is False
        Subscription.objects.update(expires_at=timezone.now() + DAY)
        assert has_renewing_subscription(alice) is True


class TestTheBackend:
    def test_its_parts_are_a_backends_own(self):
        backend = BillingBackend()
        with pytest.raises(NotImplementedError):
            backend.verifier()
        with pytest.raises(NotImplementedError):
            backend.event_id(None, {})
        with pytest.raises(NotImplementedError):
            backend.event_type(None, {})
        with pytest.raises(NotImplementedError):
            backend.event({})
        assert backend.period(BillingEvent(kind=EventKind.STARTED, at=None, product="acme_yearly")) == "yearly"

    @pytest.mark.parametrize("backend", [None, "isik.django.apps.billing.backends.EventKind", object()])
    def test_no_source_is_declared_without_one(self, settings, backend):
        isik_areas(settings).BILLING = {**isik_areas(settings).BILLING, "BACKEND": backend}

        assert declare_backend_source() is None

    @pytest.fixture
    def registry(self, monkeypatch):
        monkeypatch.setattr(sources, "sources", {})
        monkeypatch.setattr(sources, "handlers", {})
        return sources

    def test_the_backends_source_and_its_handler_are_declared(self, registry, monkeypatch):
        applied = []
        monkeypatch.setattr(
            operations, "apply", lambda event, source, received_at: applied.append((event, source, received_at))
        )

        backend = declare_backend_source()

        declared = registry.sources["revenuecat"]
        assert (declared.name, declared.verifier.header) == ("revenuecat", "Authorization")
        payload = {"event": {"id": "evt-1", "type": "TEST"}}
        assert (declared.event_id(None, payload), declared.event_type(None, payload)) == ("evt-1", "TEST")
        handler = registry.handler_for("revenuecat", "ANYTHING")
        inbound = type("Inbound", (), {"payload": payload, "received_at": "received"})()
        handler(inbound)
        assert applied == []
        payload["event"].update(type="EXPIRATION", event_timestamp_ms=0)
        handler(inbound)
        assert applied == [(backend.event(payload), "revenuecat", "received")]


class TestRevenueCat:
    def request(self, **headers):
        return RequestFactory().post("/in/revenuecat/", headers=headers)

    def test_its_requests_carry_a_secret_set_in_its_dashboard(self, settings):
        verifier = RevenueCat().verifier()
        verifier.verify(self.request(Authorization="revenuecat-test-secret"))
        with pytest.raises(Unverified, match="^The request carries no Authorization.$"):
            verifier.verify(self.request())
        with pytest.raises(Unverified):
            verifier.verify(self.request(Authorization="guess"))
        billing = dict(isik_areas(settings).BILLING)
        billing["OPTIONS"] = {"SECRETS": ["rotated-in", "revenuecat-test-secret"]}
        isik_areas(settings).BILLING = billing
        verifier.verify(self.request(Authorization="rotated-in"))
        billing["OPTIONS"] = {}
        isik_areas(settings).BILLING = billing
        with pytest.raises(Unverified):
            verifier.verify(self.request(Authorization="revenuecat-test-secret"))
        del billing["OPTIONS"]
        isik_areas(settings).BILLING = billing
        with pytest.raises(Unverified):
            verifier.verify(self.request(Authorization="revenuecat-test-secret"))

    def test_an_event_read(self, now):
        payload = {
            "event": {
                "type": "INITIAL_PURCHASE",
                "event_timestamp_ms": 1_000,
                "original_transaction_id": "sub-1",
                "app_user_id": "a",
                "original_app_user_id": "b",
                "aliases": ["c", "d"],
                "product_id": "acme_monthly",
                "entitlement_ids": ["pro", "early"],
                "expiration_at_ms": 2_000,
                "period_type": "TRIAL",
                "transferred_from": ["e"],
                "transferred_to": ["f"],
                "store": "APP_STORE",
            }
        }

        assert RevenueCat().event(payload) == BillingEvent(
            kind=EventKind.STARTED,
            at=datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC),
            reference="sub-1",
            holder_ids=("a", "b", "c", "d"),
            product="acme_monthly",
            entitlements=("pro", "early"),
            expires_at=datetime(1970, 1, 1, 0, 0, 2, tzinfo=UTC),
            in_trial=True,
            transferred_from=("e",),
            transferred_to=("f",),
            store="APP_STORE",
        )

    def test_an_event_of_little(self):
        event = RevenueCat().event({"event": {"type": "TRANSFER", "event_timestamp_ms": 0}})

        assert event == BillingEvent(
            kind=EventKind.TRANSFERRED, at=datetime(1970, 1, 1, tzinfo=UTC), holder_ids=(None, None)
        )
        assert RevenueCat().event({"event": {"type": "TRANSFER"}}).at is None

    @pytest.mark.parametrize(
        ("event_type", "reason", "kind"),
        [
            ("RENEWAL", None, EventKind.RENEWED),
            ("PRODUCT_CHANGE", None, EventKind.RENEWED),
            ("SUBSCRIPTION_EXTENDED", None, EventKind.RENEWED),
            ("CANCELLATION", "UNSUBSCRIBE", EventKind.CANCELLED),
            ("CANCELLATION", "CUSTOMER_SUPPORT", EventKind.REFUNDED),
            ("UNCANCELLATION", None, EventKind.UNCANCELLED),
            ("BILLING_ISSUE", None, EventKind.BILLING_ISSUE),
            ("EXPIRATION", "CUSTOMER_SUPPORT", EventKind.EXPIRED),
            ("TEST", None, None),
        ],
    )
    def test_each_kind(self, event_type, reason, kind):
        event = RevenueCat().event({"event": {"type": event_type, "cancel_reason": reason, "event_timestamp_ms": 0}})

        assert (event and event.kind) == kind


def test_the_subscription_model_is_named_in_the_setting(monkeypatch, settings):
    monkeypatch.delattr(settings, swapping.SUBSCRIPTION_MODEL)
    monkeypatch.delitem(SWAPPABLE_SETTINGS, swapping.SUBSCRIPTION_MODEL)

    swapping.set_defaults()

    assert getattr(settings, swapping.SUBSCRIPTION_MODEL) == "testapp.Subscription"
    assert SWAPPABLE_SETTINGS[swapping.SUBSCRIPTION_MODEL] == ("BILLING", "SUBSCRIPTION_MODEL")
