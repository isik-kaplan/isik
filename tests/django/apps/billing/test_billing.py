"""Store subscriptions as feature grants: RevenueCat's events received, applied in order, and shown."""

from datetime import UTC, datetime, timedelta

import pytest
from django.test import RequestFactory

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

    def test_apply_says_whether_it_changed_anything(self, alice, now):
        event = BillingEvent(kind=EventKind.STARTED, at=now, reference="sub-1", holder_ids=(str(alice.pk),))
        assert apply(event, source="revenuecat") is True
        # One at the same moment as the last is applied; one before it isn't.
        assert apply(event, source="revenuecat") is True
        earlier = BillingEvent(kind=EventKind.EXPIRED, at=now - DAY, reference="sub-1")
        assert apply(earlier, source="revenuecat") is False
        nobody = BillingEvent(kind=EventKind.STARTED, at=now, reference="sub-2", holder_ids=("$RCAnonymousID:1",))
        assert apply(nobody, source="revenuecat") is False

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

    def test_apply_says_whether_it_moved_anything(self, store, alice, bob, now):
        event = BillingEvent(
            kind=EventKind.TRANSFERRED, at=now, transferred_from=(str(alice.pk),), transferred_to=(str(bob.pk),)
        )
        assert apply(event, source="revenuecat") is False
        store("INITIAL_PURCHASE")
        assert apply(event, source="revenuecat") is True


class TestARenewingSubscription:
    def test_renews_and_hasnt_ended(self, store, alice, bob):
        assert has_renewing_subscription(alice) is False
        store("INITIAL_PURCHASE")
        assert has_renewing_subscription(alice) is True
        assert has_renewing_subscription(bob) is False
        store("CANCELLATION", at=DAY)
        assert has_renewing_subscription(alice) is False

    def test_one_past_its_end_doesnt(self, store, alice):
        store("INITIAL_PURCHASE", ends=-DAY)

        assert has_renewing_subscription(alice) is False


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
        monkeypatch.setattr(operations, "apply", lambda event, source: applied.append((event, source)))

        backend = declare_backend_source()

        declared = registry.sources["revenuecat"]
        assert (declared.name, declared.verifier.header) == ("revenuecat", "Authorization")
        payload = {"event": {"id": "evt-1", "type": "TEST"}}
        assert (declared.event_id(None, payload), declared.event_type(None, payload)) == ("evt-1", "TEST")
        handler = registry.handler_for("revenuecat", "ANYTHING")
        handler(type("Inbound", (), {"payload": payload})())
        assert applied == []
        payload["event"].update(type="EXPIRATION", event_timestamp_ms=0)
        handler(type("Inbound", (), {"payload": payload})())
        assert applied == [(backend.event(payload), "revenuecat")]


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
        )

    def test_an_event_of_little(self):
        event = RevenueCat().event({"event": {"type": "TRANSFER", "event_timestamp_ms": 0}})

        assert event == BillingEvent(
            kind=EventKind.TRANSFERRED, at=datetime(1970, 1, 1, tzinfo=UTC), holder_ids=(None, None)
        )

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
