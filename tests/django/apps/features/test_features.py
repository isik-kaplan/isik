"""Features, grants and overrideable settings: declaring, resolving, writing, the sweep and erasing a holder."""

from datetime import timedelta

import pgtrigger
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, ProgrammingError, connection, models, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext, isolate_apps
from django.utils import timezone

from isik.django.apps.common.forcing import ForceRefused
from isik.django.apps.features import declarations, operations, resolution, swapping, tasks
from isik.django.apps.features.declarations import AtLeast, AtMost, Default, Fixed, Setting
from isik.django.apps.features.guards import FeatureMissing, requires_feature
from isik.django.apps.features.models import Feature, FeatureGrant, SweepCursor
from isik.django.apps.features.operations import (
    GrantRefused,
    SettingForced,
    SettingInvalid,
    SettingLocked,
    SettingRefused,
    erase_holder,
    force_setting,
    grant,
    release_everything_forced_by,
    release_setting,
    revoke,
    schedule_next_sweep,
    set_setting,
    settle,
    sweep_boundaries,
)
from isik.django.apps.features.resolution import (
    Effective,
    effective,
    effective_expression,
    features_at,
    has_feature,
    has_feature_expression,
    held_features,
    holds_every_feature,
)
from isik.django.apps.tasks.declarations import NOTHING_DONE
from isik.django.conf import isik_areas
from tests.testapp.models import EmailUser, UserOverrides


pytestmark = pytest.mark.django_db

REASON = "the account is under investigation and stays short-lived until it's done"


class TestDeclaring:
    def test_a_feature_or_setting_is_declared_once(self):
        with pytest.raises(ImproperlyConfigured, match="^A feature called webhooks is declared already.$"):
            declarations.declare_feature("webhooks")
        with pytest.raises(ImproperlyConfigured, match="^A setting called theme is declared already.$"):
            declarations.declare_setting("theme", models.BooleanField(), default=False)

    def test_a_setting_needs_a_feature_that_is_declared(self):
        with pytest.raises(ImproperlyConfigured, match="^nothing needs the feature ghost, which isn't declared.$"):
            declarations.declare_setting("nothing", models.BooleanField(), default=False, feature="ghost")

    def test_each_setting_has_a_type(self):
        assert {name: setting.type for name, setting in declarations.settings.items()} == {
            "max_endpoints": "int",
            "token_lifetime_days": "int",
            "two_factor_required": "bool",
            "theme": "choice",
            "session_length": "duration",
            "display_name": "text",
            "staff_note": "text",
            "max_seats": "int_or_null",
            "accent": "choice_or_null",
        }
        assert Setting("x", models.FloatField(), 0).type == "float"
        assert Setting("x", models.DecimalField(), 0).type == "decimal"
        assert Setting("x", models.JSONField(), 0).type == "text"

    def test_a_null_label_is_kept(self, monkeypatch):
        monkeypatch.setattr(declarations, "settings", {})

        declared = declarations.declare_setting("cap", models.IntegerField(null=True), None, null_label="No limit")
        plain = declarations.declare_setting("plain", models.IntegerField(), 0)

        assert (declared.null_label, declared.type, plain.null_label, plain.type) == (
            "No limit",
            "int_or_null",
            None,
            "int",
        )

    def test_what_a_feature_unlocks(self):
        assert declarations.settings_unlocked_by("long_lived_tokens") == ["token_lifetime_days"]
        assert declarations.settings_unlocked_by("beta") == []
        assert declarations.settings_unlocked_by("seats") == ["max_seats"]

    def test_a_feature_name_carries_its_text(self):
        assert (declarations.features["webhooks"].label, declarations.features["internal_flag"].visible_to_holder) == (
            "Webhooks",
            False,
        )

    def test_bounds(self):
        assert (Default().locked(3), Fixed(0).locked(3)) == (3, 0)
        assert (AtMost(90).apply(120), AtMost(90).apply(60), AtLeast(5).apply(2), AtLeast(5).apply(9)) == (90, 60, 5, 9)
        assert Default() == Default()


class TestResolving:
    def test_the_default_until_the_holder_chooses(self, alice):
        assert effective(alice, "theme") == Effective("light", "default")

    def test_their_own_choice(self, alice, fresh):
        set_setting(alice, "theme", "dark")

        assert effective(fresh(alice), "theme") == Effective("dark", "own")

    def test_a_force_wins_and_its_release_brings_their_own_back(self, alice, fresh):
        grant(alice, "long_lived_tokens", source="manual")
        set_setting(alice, "token_lifetime_days", 60)

        force_setting(alice, "token_lifetime_days", 30, source="staff", reason=REASON)
        assert effective(fresh(alice), "token_lifetime_days") == Effective(30, "forced", "staff", REASON)

        assert release_setting(alice, "token_lifetime_days") is True
        assert effective(fresh(alice), "token_lifetime_days") == Effective(60, "own")

    def test_releasing_what_isnt_forced(self, alice, bob, fresh):
        # Another holder's force, and a row of their own that forces nothing: neither is theirs to release.
        force_setting(bob, "theme", "dark", source="account_review", reason=REASON)
        set_setting(alice, "theme", "dark")

        assert release_setting(alice, "theme") is False
        assert effective(fresh(bob), "theme").origin == "forced"

    def test_a_missing_feature_gives_the_default(self, alice):
        assert effective(alice, "max_endpoints") == Effective(0, "feature_missing")

    def test_a_missing_feature_clamps_a_bounded_one(self, alice, fresh):
        set_setting(alice, "token_lifetime_days", 120)
        assert effective(fresh(alice), "token_lifetime_days") == Effective(90, "limited")

        set_setting(alice, "token_lifetime_days", 60)
        assert effective(fresh(alice), "token_lifetime_days") == Effective(60, "own")
        assert effective(fresh(EmailUser.objects.create(username="c", email="c@x.com")), "token_lifetime_days") == (
            Effective(30, "default")
        )

    def test_the_feature_lifts_the_clamp(self, alice, fresh):
        set_setting(alice, "token_lifetime_days", 120)

        grant(alice, "long_lived_tokens", source="trial")

        assert effective(fresh(alice), "token_lifetime_days") == Effective(120, "own")

    def test_an_own_value_on_the_holder(self, alice, fresh):
        assert effective(alice, "display_name") == Effective("Alice", "own")

        set_setting(alice, "display_name", "Al")

        assert EmailUser.objects.get(pk=alice.pk).first_name == "Al"
        assert effective(fresh(alice), "display_name").value == "Al"

    def test_a_holders_reads_are_cached_until_forgotten(self, alice, django_assert_num_queries):
        effective(alice, "max_endpoints")

        with django_assert_num_queries(0):
            assert has_feature(alice, "webhooks") is False
            effective(alice, "theme")
        resolution.forget(alice)
        with django_assert_num_queries(2):
            effective(alice, "max_endpoints")

    def test_a_setting_needing_no_feature_asks_nothing_of_the_grants(self, alice, django_assert_num_queries):
        with django_assert_num_queries(1):
            assert effective(alice, "theme") == Effective("light", "default")
        with django_assert_num_queries(1):
            assert has_feature(alice, "webhooks") is False

    def test_a_forced_setting_asks_nothing_of_the_grants(self, alice, fresh, django_assert_num_queries):
        force_setting(alice, "max_endpoints", 2, source="staff", reason=REASON)
        alice = fresh(alice)

        with django_assert_num_queries(1):
            assert effective(alice, "max_endpoints").value == 2

    def test_an_overrides_row_loaded_with_the_holder_is_used(self, alice, bob, django_assert_num_queries):
        set_setting(alice, "theme", "dark")

        with django_assert_num_queries(1):
            loaded = {user.pk: user for user in EmailUser.objects.select_related("setting_overrides")}
            assert effective(loaded[alice.pk], "theme") == Effective("dark", "own")
            assert effective(loaded[bob.pk], "theme") == Effective("light", "default")

    def test_grants_loaded_with_some_other_relation_are_asked_for(self, alice, django_assert_num_queries):
        grant(alice, "webhooks", source="manual")
        (loaded,) = EmailUser.objects.prefetch_related("groups")

        with django_assert_num_queries(1):
            assert has_feature(loaded, "webhooks") is True

    def test_grants_loaded_with_the_holder_are_used_in_force_alone(self, monkeypatch, django_assert_num_queries):
        now = timezone.now()
        terms = {
            "starts_now": dict(starts_at=now),
            "ends_later": dict(starts_at=now - timedelta(days=1), expires_at=now + timedelta(days=1)),
            "starts_later": dict(starts_at=now + timedelta(days=1)),
            "ended_now": dict(starts_at=now - timedelta(days=1), expires_at=now),
            "revoked": dict(starts_at=now - timedelta(days=1)),
        }
        holders, webhooks = {}, Feature.objects.get(name="webhooks")
        for name, made in terms.items():
            holders[name] = EmailUser.objects.create(username=name, email=f"{name}@example.com")
            FeatureGrant.objects.create(holder=holders[name], feature=webhooks, source="manual", **made)
        FeatureGrant.objects.filter(holder=holders["revoked"]).update(status="revoked")
        loaded = {name: with_grants_loaded(EmailUser.objects.get(pk=holder.pk)) for name, holder in holders.items()}
        monkeypatch.setattr(timezone, "now", lambda: now)

        with django_assert_num_queries(0):
            holding = {name: has_feature(holder, "webhooks") for name, holder in loaded.items()}

        assert holding == {
            "starts_now": True,
            "ends_later": True,
            "starts_later": False,
            "ended_now": False,
            "revoked": False,
        }

    def test_grants_loaded_without_their_features_are_read_again_once(self, alice, django_assert_num_queries):
        grant(alice, "webhooks", source="manual")
        loaded = EmailUser.objects.get(pk=alice.pk)
        grants = FeatureGrant.objects.filter(holder=alice)
        list(grants)
        loaded._prefetched_objects_cache = {"grants": grants}

        # A grant's feature one at a time would be a query each: the grants are read again with theirs.
        with django_assert_num_queries(1):
            assert has_feature(loaded, "webhooks")

    def test_a_write_forgets_what_was_loaded_with_the_holder(self, alice):
        set_setting(alice, "theme", "dark")
        (loaded,) = EmailUser.objects.filter(pk=alice.pk).select_related("setting_overrides")
        with_grants_loaded(loaded)
        assert (has_feature(loaded, "webhooks"), effective(loaded, "theme").value) == (False, "dark")

        grant(loaded, "webhooks", source="manual")
        set_setting(loaded, "theme", "light")

        assert (has_feature(loaded, "webhooks"), effective(loaded, "theme").value) == (True, "light")
        assert list(loaded._prefetched_objects_cache) == ["groups"]

    def test_an_unsaved_holder_holds_nothing_and_has_no_overrides(self, django_assert_num_queries):
        unsaved = EmailUser(first_name="Una")

        with django_assert_num_queries(0):
            assert effective(unsaved, "display_name") == Effective("Una", "own")
            assert effective(unsaved, "token_lifetime_days") == Effective(30, "default")
            assert held_features(unsaved) == set()

    def test_with_no_overrides_model_nothing_is_asked_for_them(self, alice, settings, django_assert_num_queries):
        settings.ISIK_FEATURES_OVERRIDES_MODEL = None

        with django_assert_num_queries(0):
            assert effective(alice, "theme") == Effective("light", "default")

    def test_only_grants_in_force(self, alice, fresh):
        now = timezone.now()
        grant(alice, "webhooks", source="manual", starts_at=now + timedelta(days=1))
        grant(alice, "beta", source="trial", starts_at=now - timedelta(days=2), expires_at=now - timedelta(days=1))
        grant(alice, "long_lived_tokens", source="manual")
        revoke(alice, "long_lived_tokens")

        assert resolution.held_features(fresh(alice)) == set()

    def test_in_sql_as_in_python(self, alice, bob, fresh):
        grant(alice, "long_lived_tokens", source="manual")
        set_setting(alice, "token_lifetime_days", 200)
        set_setting(bob, "token_lifetime_days", 120)
        force_setting(bob, "theme", "dark", source="staff", reason=REASON)
        carol = EmailUser.objects.create(username="carol", email="carol@example.com", first_name="Carol")
        # None of these unlocks anything for them now: another feature, one to come, one revoked.
        set_setting(carol, "token_lifetime_days", 150)
        grant(carol, "beta", source="manual")
        grant(bob, "long_lived_tokens", source="trial", starts_at=timezone.now() + timedelta(days=1))
        grant(carol, "long_lived_tokens", source="manual")
        revoke(carol, "long_lived_tokens")
        set_setting(alice, "session_length", timedelta(hours=2))
        set_setting(carol, "theme", "dark")

        dave = EmailUser.objects.create(username="dave", email="dave@example.com")
        for name in ("token_lifetime_days", "theme", "max_endpoints", "display_name", "session_length", "staff_note"):
            annotated = dict(
                EmailUser.objects.filter(pk__in=[alice.pk, bob.pk, carol.pk, dave.pk])
                .annotate(value=effective_expression(name))
                .values_list("pk", "value")
            )
            assert annotated == {user.pk: effective(fresh(user), name).value for user in (alice, bob, carol, dave)}, (
                name
            )

    def test_sql_clamps_from_below_too(self, alice, monkeypatch):
        setting = declarations.settings["token_lifetime_days"]
        monkeypatch.setitem(
            declarations.settings,
            "token_lifetime_days",
            Setting(**{**setting.__dict__, "without_feature": AtLeast(45)}),
        )
        set_setting(alice, "token_lifetime_days", 10)

        annotated = EmailUser.objects.filter(pk=alice.pk).annotate(value=effective_expression("token_lifetime_days"))
        assert annotated.get().value == 45


class TestHoldingEveryFeature:
    """`HOLDS_EVERY_FEATURE` - holders holding every declared feature with no grant, in Python and SQL alike."""

    EVERY = {"webhooks", "long_lived_tokens", "beta", "internal_flag", "seats", "extra_storage"}

    @pytest.fixture(params=["field", "q", "q_asked"])
    def declared(self, request, settings):
        every = {"field": "is_staff", "q": models.Q(username="alice"), "q_asked": models.Q(username__iexact="ALICE")}
        every = every[request.param]
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "HOLDS_EVERY_FEATURE": every}
        return request.param

    @pytest.fixture
    def platform(self, alice):
        EmailUser.objects.filter(pk=alice.pk).update(is_staff=True)
        alice.refresh_from_db()
        return alice

    def test_unset_holds_nothing_of_its_own(self, platform):
        assert holds_every_feature(platform) is False
        assert resolution.every_feature_condition() is None
        assert held_features(platform) == set()

    def test_every_declared_feature(self, declared, platform, bob, fresh):
        assert (holds_every_feature(platform), holds_every_feature(bob)) == (True, False)
        assert held_features(platform) == self.EVERY
        assert features_at(platform) == features_at(platform, timezone.now() - timedelta(days=1)) == self.EVERY
        assert has_feature(platform, "webhooks") is True
        assert (held_features(fresh(bob)), features_at(bob)) == (set(), set())

    def test_every_setting_resolves_as_unlocked(self, declared, platform, fresh):
        set_setting(platform, "token_lifetime_days", 120)

        assert effective(fresh(platform), "token_lifetime_days") == Effective(120, "own")
        assert effective(fresh(platform), "max_endpoints").origin == "default"

    def test_a_field_is_read_off_the_holder(self, settings, platform, django_assert_num_queries):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "HOLDS_EVERY_FEATURE": "is_staff"}
        unsaved = EmailUser(username="new", is_staff=True)

        with django_assert_num_queries(0):
            assert has_feature(platform, "beta") is True
            assert holds_every_feature(unsaved) is True

    def test_grants_loaded_with_it_dont_narrow_it(self, declared, platform):
        grant(platform, "beta", source="manual")
        loaded = with_grants_loaded(EmailUser.objects.get(pk=platform.pk))

        assert held_features(loaded) == self.EVERY

    @pytest.mark.parametrize(
        "every",
        [
            models.Q(is_staff=True),
            models.Q(username__exact="alice"),
            models.Q(manager_id=None),
            ~models.Q(username="alice"),
            models.Q(username="bob") | models.Q(is_staff=True),
            models.Q(username="bob") | models.Q(is_staff=False),
            models.Q(username="alice") & models.Q(is_staff=False),
            models.Q(username="alice") ^ models.Q(is_staff=True),
            models.Q(username="alice") ^ models.Q(is_staff=False),
            models.Q(username="alice") ^ models.Q(is_staff=True) ^ models.Q(is_superuser=False),
            models.Q(models.Q(username="bob") | models.Q(username="alice"), is_superuser=False),
        ],
    )
    def test_a_q_on_its_own_columns_is_read_off_the_holder(self, settings, every, platform, django_assert_num_queries):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "HOLDS_EVERY_FEATURE": every}
        in_sql = EmailUser.objects.filter(pk=platform.pk).filter(every).exists()

        with django_assert_num_queries(0):
            assert holds_every_feature(platform) is in_sql
            assert holds_every_feature(EmailUser(username="alice", is_staff=True)) is in_sql

    @pytest.mark.parametrize(
        "every",
        [
            models.Q(username__iexact="ALICE"),
            models.Q(username=models.F("username")),
            models.Q(pk=models.F("pk")),
            models.Q(models.Q(is_staff=True), username__startswith="ali"),
            models.Q(),
        ],
    )
    def test_any_other_q_asks_the_row_once(self, settings, every, platform, django_assert_num_queries):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "HOLDS_EVERY_FEATURE": every}

        with django_assert_num_queries(1):
            assert holds_every_feature(platform) is True
            assert holds_every_feature(platform) is True
        with django_assert_num_queries(0):
            assert holds_every_feature(EmailUser(username="alice", is_staff=True)) is False

    def test_a_deferred_column_asks_the_row(self, settings, platform, django_assert_num_queries):
        isik_areas(settings).FEATURES = {
            **isik_areas(settings).FEATURES,
            "HOLDS_EVERY_FEATURE": models.Q(is_staff=True),
        }
        deferred = EmailUser.objects.only("username").get(pk=platform.pk)

        with django_assert_num_queries(1):
            assert holds_every_feature(deferred) is True
        assert "is_staff" in deferred.get_deferred_fields()

    @isolate_apps("tests.testapp")
    def test_a_column_with_its_own_collation_is_left_to_the_database(self):
        class Collated(models.Model):
            name = models.CharField(max_length=10, db_collation="C")
            other = models.CharField(max_length=10)

            class Meta:
                app_label = "testapp"

        row = Collated(name="a", other="a")

        assert resolution._read_lookup(row, "name", "a") is None
        assert resolution._read_lookup(row, "other", "a") is True

    def test_a_grant_to_it_tells_nothing(self, declared, platform, heard):
        grant(platform, "long_lived_tokens", source="manual")

        assert heard == []

    def test_in_sql_as_in_python(self, declared, platform, bob, fresh):
        set_setting(platform, "token_lifetime_days", 200)
        set_setting(bob, "token_lifetime_days", 120)
        grant(bob, "beta", source="manual")
        holders = EmailUser.objects.filter(pk__in=[platform.pk, bob.pk])

        for name in ("token_lifetime_days", "max_endpoints"):
            annotated = dict(holders.annotate(value=effective_expression(name)).values_list("pk", "value"))
            assert annotated == {user.pk: effective(fresh(user), name).value for user in (platform, bob)}, name
        for feature in self.EVERY:
            filtered = set(holders.filter(has_feature_expression(feature)).values_list("pk", flat=True))
            assert filtered == {user.pk for user in (platform, bob) if has_feature(fresh(user), feature)}, feature
        assert set(holders.filter(has_feature_expression("beta")).values_list("pk", flat=True)) == {
            platform.pk,
            bob.pk,
        }


class TestWriting:
    def test_a_grant_names_a_declared_feature_and_a_source(self, alice):
        with pytest.raises(GrantRefused, match="^No feature called ghost is declared.$"):
            grant(alice, "ghost", source="manual")
        with pytest.raises(GrantRefused, match="^gift isn't one of GRANT_SOURCES.$"):
            grant(alice, "webhooks", source="gift")

    def test_a_declared_feature_without_its_row_is_refused_until_migrate_mirrors_it(self, alice):
        model = swapping.get_feature_model()
        with pgtrigger.ignore(f"{model._meta.label}:protect_feature_delete"):
            model._default_manager.filter(name="webhooks").delete()

        with pytest.raises(GrantRefused, match="^webhooks is declared but has no row yet - run migrate.$"):
            grant(alice, "webhooks", source="manual")
        with pytest.raises(GrantRefused, match="^webhooks is declared but has no row yet - run migrate.$"):
            settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=None)

    def test_a_grant_records_its_terms(self, alice):
        made = grant(alice, "webhooks", source="subscription", reference="inv-7")

        # Starting as it's written, at the moment it's written.
        assert made.starts_at == made.created_at

        assert (made.feature.name, made.source, made.reference, made.status) == (
            "webhooks",
            "subscription",
            "inv-7",
            "active",
        )

    def test_a_grant_model_validating_itself_as_its_saved(self, alice, monkeypatch):
        saved = FeatureGrant.save

        def validated(grant, *args, **kwargs):
            grant.full_clean()
            assert grant.feature.name == "webhooks"
            saved(grant, *args, **kwargs)

        monkeypatch.setattr(FeatureGrant, "save", validated)

        assert grant(alice, "webhooks", source="manual").feature.name == "webhooks"
        assert settle(alice, "webhooks", source="trial", reference="t-1", expires_at=None).feature.name == "webhooks"

    def test_revoking_counts_what_it_revoked(self, alice):
        grant(alice, "webhooks", source="manual")
        grant(alice, "webhooks", source="trial")

        assert (revoke(alice, "webhooks"), revoke(alice, "webhooks")) == (2, 0)

    def test_a_revoke_narrowed_to_a_source_and_a_reference(self, alice):
        grant(alice, "webhooks", source="manual")
        grant(alice, "webhooks", source="subscription", reference="inv-1")
        grant(alice, "webhooks", source="subscription", reference="inv-2")
        grant(alice, "webhooks", source="trial", reference="inv-1")

        assert revoke(alice, "webhooks", source="subscription", reference="inv-1") == 1
        assert revoke(alice, "webhooks", source="subscription") == 1
        assert revoke(alice, "webhooks", reference="inv-1") == 1
        assert has_feature(alice, "webhooks")
        # An empty reference narrows to the grants made with none - not to every grant.
        assert revoke(alice, "webhooks", reference="") == 1
        assert not has_feature(alice, "webhooks")

    def test_a_setting_that_isnt_declared(self, alice):
        with pytest.raises(SettingRefused, match="^No setting called ghost is declared.$"):
            set_setting(alice, "ghost", 1)
        with pytest.raises(SettingRefused):
            release_setting(alice, "ghost")

    def test_a_value_the_setting_doesnt_take(self, alice):
        with pytest.raises(SettingInvalid, match="is not a valid choice"):
            set_setting(alice, "theme", "neon")
        with pytest.raises(SettingInvalid):
            force_setting(alice, "max_endpoints", 99, source="staff", reason=REASON)
        assert SettingInvalid.code == "setting_invalid"

    def test_a_forced_setting_isnt_the_holders_to_change(self, alice):
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)

        with pytest.raises(SettingForced, match="^theme is forced, so it can't be changed.$"):
            set_setting(alice, "theme", "light")
        assert SettingForced.code == "setting_forced"

    def test_a_locked_setting_has_nothing_to_choose(self, alice):
        with pytest.raises(SettingLocked, match="^max_endpoints needs a feature you don't have.$"):
            set_setting(alice, "max_endpoints", 3)
        assert SettingLocked.code == "setting_locked"

    def test_forcing_needs_a_declared_source_and_a_reason(self, alice):
        with pytest.raises(ForceRefused):
            force_setting(alice, "theme", "dark", source="staff", reason="short")
        with pytest.raises(ForceRefused):
            force_setting(alice, "theme", "dark", source="nobody", reason=REASON)

    def test_a_source_staff_cant_lift(self, alice):
        force_setting(alice, "theme", "dark", source="account_review", reason=REASON)

        with pytest.raises(ForceRefused):
            release_setting(alice, "theme")
        assert release_setting(alice, "theme", by_operator=False) is True

    def test_the_overrides_row_is_made_on_the_first_write(self, alice):
        assert not UserOverrides.objects.exists()

        set_setting(alice, "theme", "dark")

        assert UserOverrides.objects.get().theme == "dark"


class TestReleasingEverythingASourceForced:
    def test_what_it_forced_and_nothing_else(self, alice, fresh, heard):
        set_setting(alice, "theme", "dark")
        force_setting(alice, "theme", "light", source="staff", reason=REASON)
        force_setting(alice, "session_length", timedelta(hours=1), source="staff", reason=REASON)
        force_setting(alice, "token_lifetime_days", 7, source="automated", reason="locked down")
        heard.clear()

        assert release_everything_forced_by(alice, source="staff") == 2

        assert effective(fresh(alice), "theme") == Effective("dark", "own")
        assert effective(alice, "session_length").origin == "default"
        assert effective(alice, "token_lifetime_days") == Effective(7, "forced", "automated", "locked down")
        assert heard == [
            ("setting", alice.pk, "theme", "light", "dark"),
            ("setting", alice.pk, "session_length", timedelta(hours=1), timedelta(hours=8)),
        ]

    def test_a_source_staff_cant_lift_lifts_itself(self, alice, fresh):
        force_setting(alice, "theme", "dark", source="account_review", reason=REASON)

        with pytest.raises(ForceRefused, match="can only be lifted by it"):
            release_everything_forced_by(alice, source="account_review")
        assert release_everything_forced_by(alice, source="account_review", by_operator=False) == 1
        assert effective(fresh(alice), "theme").origin == "default"

    def test_nothing_it_forced_changes_nothing(self, alice):
        assert release_everything_forced_by(alice, source="staff") == 0
        force_setting(alice, "theme", "dark", source="automated", reason="locked down")

        # No write, so the row's version - a holder's ETag - doesn't move.
        with CaptureQueriesContext(connection) as queries:
            assert release_everything_forced_by(alice, source="staff") == 0
        assert not [query for query in queries.captured_queries if query["sql"].startswith("UPDATE")]

    def test_a_source_that_isnt_declared(self, alice):
        with pytest.raises(ForceRefused, match="No force source"):
            release_everything_forced_by(alice, source="nobody")


class TestTelling:
    def test_a_grant_tells_its_feature_and_what_it_moved(self, alice, heard):
        set_setting(alice, "token_lifetime_days", 120)
        heard.clear()

        grant(alice, "long_lived_tokens", source="manual")
        grant(alice, "long_lived_tokens", source="trial")

        assert heard == [
            ("feature", alice.pk, "long_lived_tokens", True),
            ("setting", alice.pk, "token_lifetime_days", 90, 120),
        ]

    def test_a_revoke_tells_what_it_moved(self, alice, heard):
        grant(alice, "webhooks", source="manual")
        heard.clear()

        revoke(alice, "webhooks")
        revoke(alice, "webhooks")

        assert heard == [("feature", alice.pk, "webhooks", False), ("setting", alice.pk, "max_endpoints", 5, 0)]

    def test_a_grant_to_come_tells_nothing_yet(self, alice, heard):
        grant(alice, "webhooks", source="manual", starts_at=timezone.now() + timedelta(days=1))

        assert heard == []

    def test_a_force_and_a_write_tell_what_they_moved(self, alice, heard):
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)
        force_setting(alice, "theme", "dark", source="automated", reason="again")
        set_setting(alice, "session_length", timedelta(hours=1))

        assert heard == [
            ("setting", alice.pk, "theme", "light", "dark"),
            ("setting", alice.pk, "session_length", timedelta(hours=8), timedelta(hours=1)),
        ]


class TestSettling:
    def held(self, holder):
        return list(
            FeatureGrant.objects.filter(holder=holder, status="active").values_list("source", "reference", "expires_at")
        )

    def test_it_grants_what_isnt_held_yet_and_keeps_what_ends_as_asked(self, alice):
        end = timezone.now() + timedelta(days=30)
        made = settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=end)

        assert settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=end) == made
        assert FeatureGrant.objects.filter(holder=alice).count() == 1
        assert self.held(alice) == [("subscription", "sub-1", end)]

    def test_a_new_end_revokes_what_stood_and_grants_in_its_place(self, alice):
        end = timezone.now() + timedelta(days=30)
        first = settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=end)
        moved = settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=end + timedelta(days=30))

        first.refresh_from_db()
        assert (first.status, moved.status, moved.feature.name) == ("revoked", "active", "webhooks")
        assert self.held(alice) == [("subscription", "sub-1", end + timedelta(days=30))]
        assert settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=None).expires_at is None

    def test_it_touches_only_its_own_grant(self, alice, bob):
        end = timezone.now() + timedelta(days=30)
        for holder, source, reference in [
            (alice, "manual", "sub-1"),
            (alice, "subscription", "sub-2"),
            (alice, "subscription", ""),
            (bob, "subscription", "sub-1"),
        ]:
            grant(holder, "webhooks", source=source, reference=reference)
        grant(alice, "beta", source="subscription", reference="sub-1")

        settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=end)

        assert FeatureGrant.objects.filter(status="revoked").count() == 0
        assert FeatureGrant.objects.filter(holder=alice, status="active").count() == 5

    def test_every_grant_standing_under_it_gives_way_to_one(self, alice):
        for _ in range(2):
            grant(alice, "webhooks", source="subscription", reference="sub-1")

        settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=None)

        assert self.held(alice) == [("subscription", "sub-1", None)]

    def test_it_is_refused_as_a_grant_is(self, alice):
        with pytest.raises(GrantRefused, match="^No feature called ghost is declared.$"):
            settle(alice, "ghost", source="subscription", reference="sub-1", expires_at=None)
        with pytest.raises(GrantRefused, match="^gift isn't one of GRANT_SOURCES.$"):
            settle(alice, "webhooks", source="gift", reference="sub-1", expires_at=None)

    def test_it_tells_only_what_it_moved(self, alice, heard):
        now = timezone.now()
        settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=now + timedelta(days=30))
        settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=now + timedelta(days=60))
        settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=now - timedelta(days=1))
        settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=now + timedelta(days=90))

        assert heard == [
            ("feature", alice.pk, "webhooks", True),
            ("setting", alice.pk, "max_endpoints", 0, 5),
            ("feature", alice.pk, "webhooks", False),
            ("setting", alice.pk, "max_endpoints", 5, 0),
            ("feature", alice.pk, "webhooks", True),
            ("setting", alice.pk, "max_endpoints", 0, 5),
        ]

    def test_an_end_schedules_the_sweep(self, alice, monkeypatch, django_capture_on_commit_callbacks):
        scheduled = []
        monkeypatch.setattr(operations, "schedule_next_sweep", lambda: scheduled.append(True))
        with django_capture_on_commit_callbacks(execute=True):
            settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=None)
        with django_capture_on_commit_callbacks(execute=True):
            settle(alice, "webhooks", source="subscription", reference="sub-1", expires_at=timezone.now())

        assert scheduled == [True]


def revoked_at(grant, when):
    """Moves the revoke in `grant`'s history to `when` - a test can't wait for one to come about later."""
    events = FeatureGrant.pgh_event_model
    with pgtrigger.ignore(f"{events._meta.label}:append_only"):
        events.objects.filter(pgh_obj=grant, status="revoked").update(pgh_created_at=when)


class TestRevokingInHistory:
    def test_a_revoke_is_its_status_and_a_moment_in_its_history(self, alice):
        made = grant(alice, "beta", source="manual")

        assert revoke(alice, "beta") == 1

        made.refresh_from_db()
        assert made.status == "revoked"
        (revoked,) = FeatureGrant.pgh_event_model.objects.filter(pgh_obj=made, status="revoked")
        assert revoked.pgh_label == "update"
        assert revoke(alice, "beta") == 0

    def test_now_its_status_says(self, alice, django_assert_num_queries):
        grant(alice, "beta", source="manual")
        revoke(alice, "beta")

        with CaptureQueriesContext(connection) as queries:
            assert features_at(alice) == set()
        # The column, not the history: now never reads it.
        assert FeatureGrant.pgh_event_model._meta.db_table not in queries.captured_queries[0]["sql"]

    def test_another_moment_reads_when_from_its_history(self, alice):
        now = timezone.now()
        made = grant(alice, "beta", source="manual", starts_at=now - timedelta(days=2))
        revoke(alice, "beta")
        revoked_at(made, now - timedelta(days=1))

        assert features_at(alice, now - timedelta(days=1, hours=1)) == {"beta"}
        assert features_at(alice, now - timedelta(days=1)) == set()
        assert features_at(alice, now) == set()
        assert features_at(alice, now + timedelta(days=1)) == set()

    def test_each_grant_is_read_by_its_own_revoke(self, alice):
        # Another grant's revoke, later, says nothing of this one's.
        now = timezone.now()
        early = grant(alice, "beta", source="manual", starts_at=now - timedelta(days=3))
        late = grant(alice, "webhooks", source="manual", starts_at=now - timedelta(days=3))
        revoke(alice, "beta")
        revoke(alice, "webhooks")
        revoked_at(early, now - timedelta(days=2))
        revoked_at(late, now - timedelta(hours=1))

        assert features_at(alice, now - timedelta(days=1)) == {"webhooks"}

    def test_a_standing_grant_at_another_moment(self, alice):
        now = timezone.now()
        grant(alice, "beta", source="manual", starts_at=now - timedelta(days=2))

        assert features_at(alice, now - timedelta(days=1)) == {"beta"}

    def test_the_sweep_tells_a_boundary_its_grant_was_revoked_after(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        made = grant(alice, "beta", source="trial", expires_at=now + timedelta(hours=1))
        revoke(alice, "beta")
        revoked_at(made, now + timedelta(hours=2))
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=3)) == 1
        assert heard == [("feature", alice.pk, "beta", False)]

    def test_and_not_one_it_was_revoked_before(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        made = grant(alice, "beta", source="trial", expires_at=now + timedelta(hours=2))
        revoke(alice, "beta")
        revoked_at(made, now + timedelta(hours=1))
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=3)) == 0
        assert heard == []


class TestTheSweep:
    def test_the_first_sweep_starts_the_clock(self):
        assert sweep_boundaries() == 0
        assert SweepCursor.objects.count() == 1

    def test_a_grant_starting_and_ending_later_is_told_each_as_of_its_moment(self, alice, heard):
        # Both between two sweeps, and the sweep run long after: each told as it was then, in order.
        now = timezone.now()
        sweep_boundaries(now)
        set_setting(alice, "token_lifetime_days", 120)
        grant(
            alice,
            "long_lived_tokens",
            source="trial",
            starts_at=now + timedelta(hours=1),
            expires_at=now + timedelta(hours=2),
        )
        heard.clear()

        assert sweep_boundaries(now + timedelta(days=1)) == 2

        assert heard == [
            ("feature", alice.pk, "long_lived_tokens", True),
            ("setting", alice.pk, "token_lifetime_days", 90, 120),
            ("feature", alice.pk, "long_lived_tokens", False),
            ("setting", alice.pk, "token_lifetime_days", 120, 90),
        ]
        assert SweepCursor.objects.get().swept_at == now + timedelta(days=1)

    def test_a_start_told_when_it_was_granted_isnt_told_again(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now - timedelta(hours=1))
        grant(alice, "webhooks", source="manual")
        grant(alice, "beta", source="manual", starts_at=now - timedelta(minutes=30))
        heard.clear()

        assert sweep_boundaries(now + timedelta(minutes=1)) == 0
        assert heard == []

    def test_an_end_is_the_sweeps_even_for_a_grant_started_when_written(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        grant(alice, "long_lived_tokens", source="trial", expires_at=now + timedelta(hours=1))
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=2)) == 1
        assert heard == [("feature", alice.pk, "long_lived_tokens", False)]

    def test_a_boundary_another_grant_covers_tells_nothing(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        grant(alice, "beta", source="manual")
        grant(alice, "beta", source="trial", starts_at=now + timedelta(hours=1), expires_at=now + timedelta(hours=2))
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=3)) == 2
        assert heard == []

    def test_a_setting_the_boundary_doesnt_move_isnt_told(self, alice, heard):
        # Their own 30 is under the 90 ceiling either way: the feature moves, the setting doesn't.
        now = timezone.now()
        sweep_boundaries(now)
        grant(alice, "long_lived_tokens", source="trial", starts_at=now + timedelta(hours=1))
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=2)) == 1
        assert heard == [("feature", alice.pk, "long_lived_tokens", True)]

    def test_a_revoked_grants_later_boundaries_arent_told(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        grant(alice, "beta", source="trial", starts_at=now + timedelta(hours=1))
        grant(alice, "webhooks", source="trial", expires_at=now + timedelta(hours=1))
        revoke(alice, "beta")
        revoke(alice, "webhooks")
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=2)) == 0
        assert heard == []

    def test_a_grant_over_before_it_was_written_tells_nothing(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now - timedelta(days=10))
        heard.clear()
        grant(alice, "beta", source="manual", starts_at=now - timedelta(days=9), expires_at=now - timedelta(days=8))

        assert sweep_boundaries(now + timedelta(minutes=1)) == 0
        assert heard == []


class TestTheNextBoundarySweep:
    @pytest.fixture(autouse=True)
    def next_boundary(self, settings):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "SWEEP": "next_boundary"}

    @pytest.fixture
    def scheduled(self, monkeypatch):
        """When each sweep run scheduled is due."""
        due = []
        monkeypatch.setattr(tasks.sweep_boundaries, "apply_async", lambda **options: due.append(options["eta"]))
        return due

    @pytest.fixture
    def now(self):
        now = timezone.now()
        SweepCursor.objects.create(swept_at=now)
        return now

    def test_with_interval_nothing_is_scheduled(self, settings, alice, scheduled, django_capture_on_commit_callbacks):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "SWEEP": "interval"}
        with django_capture_on_commit_callbacks(execute=True):
            grant(alice, "beta", source="trial", starts_at=timezone.now() + timedelta(minutes=5))

        assert schedule_next_sweep() is None
        assert sweep_boundaries() == 0
        assert scheduled == []

    def test_before_the_first_sweep_one_is_scheduled_at_once(self, scheduled):
        now = timezone.now()

        assert schedule_next_sweep(now) == now
        assert scheduled == [now]
        assert not SweepCursor.objects.exists()

    def test_with_no_boundary_to_come_nothing_is(self, alice, now, scheduled):
        grant(alice, "beta", source="manual")
        grant(alice, "webhooks", source="manual", expires_at=now - timedelta(minutes=1))

        assert schedule_next_sweep(now) is None
        assert scheduled == []
        assert SweepCursor.objects.get().next_sweep_at is None

    @pytest.mark.parametrize("field", ["starts_at", "expires_at"])
    def test_the_earliest_boundary_to_come(self, alice, now, scheduled, field):
        grant(alice, "beta", source="trial", **{field: now + timedelta(minutes=20)})
        grant(alice, "webhooks", source="trial", **{field: now + timedelta(minutes=10)})
        grant(alice, "long_lived_tokens", source="trial", **{field: now + timedelta(minutes=30)})

        assert schedule_next_sweep(now) == now + timedelta(minutes=10)
        assert scheduled == [now + timedelta(minutes=10)]
        assert SweepCursor.objects.get().next_sweep_at == now + timedelta(minutes=10)

    def test_a_start_and_an_end_compared(self, alice, now, scheduled):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=20))
        grant(alice, "webhooks", source="trial", expires_at=now + timedelta(minutes=10))

        assert schedule_next_sweep(now) == now + timedelta(minutes=10)

    def test_a_revoked_grants_boundary_isnt_one(self, alice, now, scheduled):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10))
        revoke(alice, "beta")

        assert schedule_next_sweep(now) is None

    @pytest.mark.parametrize("field", ["starts_at", "expires_at"])
    def test_a_boundary_before_its_grant_was_written_isnt_one(self, alice, now, scheduled, field):
        # After the moment asked about, but before its writing - told by grant() itself, or never in force.
        grant(alice, "beta", source="trial", **{field: now - timedelta(minutes=5)})

        assert schedule_next_sweep(now - timedelta(minutes=10)) is None

    def test_no_further_than_the_lookahead(self, settings, alice, now, scheduled):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "SWEEP_LOOKAHEAD": timedelta(minutes=15)}
        grant(alice, "beta", source="trial", starts_at=now + timedelta(days=30))

        assert schedule_next_sweep(now) == now + timedelta(minutes=15)

    def test_the_default_lookahead_is_an_hour(self, alice, now, scheduled):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(days=30))

        assert schedule_next_sweep(now) == now + timedelta(hours=1)

    def test_one_due_no_later_stands(self, alice, now, scheduled):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10))
        SweepCursor.objects.update(next_sweep_at=now + timedelta(minutes=10))

        assert schedule_next_sweep(now) is None
        SweepCursor.objects.update(next_sweep_at=now + timedelta(minutes=5))
        assert schedule_next_sweep(now) is None
        assert scheduled == []

    def test_scheduling_writes_only_when_its_due(self, alice, now, scheduled):
        # Where the sweep got to is the sweep's alone - never written back from a cursor read here.
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10))

        with CaptureQueriesContext(connection) as queries:
            schedule_next_sweep(now)

        (update,) = [query["sql"] for query in queries.captured_queries if query["sql"].startswith("UPDATE")]
        assert '"next_sweep_at"' in update
        assert '"swept_at"' not in update

    def test_one_due_later_is_brought_forward(self, alice, now, scheduled):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10))
        SweepCursor.objects.update(next_sweep_at=now + timedelta(minutes=30))

        assert schedule_next_sweep(now) == now + timedelta(minutes=10)
        assert SweepCursor.objects.get().next_sweep_at == now + timedelta(minutes=10)

    @pytest.mark.parametrize("ago", [timedelta(0), timedelta(minutes=5)])
    def test_one_due_already_was_lost(self, alice, now, scheduled, ago):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10))
        SweepCursor.objects.update(next_sweep_at=now - ago)

        assert schedule_next_sweep(now) == now + timedelta(minutes=10)

    def test_a_grant_with_a_boundary_to_come_schedules_once_committed(
        self, alice, now, scheduled, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks() as callbacks:
            grant(alice, "beta", source="trial", starts_at=timezone.now() + timedelta(minutes=10))
            assert scheduled == []

        assert len(callbacks) == 1
        callbacks[0]()
        assert len(scheduled) == 1

    def test_a_grant_ending_later_schedules(self, alice, now, scheduled, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            grant(alice, "beta", source="trial", expires_at=timezone.now() + timedelta(minutes=10))

        assert len(scheduled) == 1

    def test_a_grant_with_no_boundary_to_come_doesnt(self, alice, now, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks() as callbacks:
            grant(alice, "beta", source="manual")

        assert callbacks == []

    def test_each_sweep_schedules_the_next(self, alice, now, scheduled):
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10), expires_at=now + timedelta(hours=2))
        SweepCursor.objects.update(next_sweep_at=now + timedelta(minutes=10))

        assert sweep_boundaries(now + timedelta(minutes=10)) == 1
        assert scheduled == [now + timedelta(minutes=10) + timedelta(hours=1)]

    def test_the_first_sweep_schedules_the_next(self, alice, scheduled):
        now = timezone.now()
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=10))

        assert sweep_boundaries(now) == 0
        assert scheduled == [now + timedelta(minutes=10)]


class TestTheGrantLedger:
    def test_a_grant_is_never_deleted(self, alice):
        grant(alice, "webhooks", source="manual")

        with transaction.atomic(), pytest.raises(ProgrammingError, match="Cannot delete"):
            FeatureGrant.objects.all().delete()

    def test_nor_truncated(self):
        # On an empty table: a grant written in this transaction leaves deferred key checks a TRUNCATE won't pass.
        with pytest.raises(ProgrammingError, match="Cannot truncate"), connection.cursor() as cursor:
            cursor.execute(f"TRUNCATE {FeatureGrant._meta.db_table}")

    def test_its_terms_never_change_and_its_revoke_is_written_once(self, alice):
        made = grant(alice, "webhooks", source="manual")

        with transaction.atomic(), pytest.raises(ProgrammingError, match="Cannot update"):
            FeatureGrant.objects.filter(pk=made.pk).update(source="trial")
        FeatureGrant.objects.filter(pk=made.pk).update(status="revoked")
        with transaction.atomic(), pytest.raises(ProgrammingError, match="Cannot update"):
            FeatureGrant.objects.filter(pk=made.pk).update(status="active")

    def test_a_grant_is_never_written_revoked(self, alice):
        # Its history would hold no revoke to say when.
        with transaction.atomic(), pytest.raises(ProgrammingError, match="Cannot insert"):
            FeatureGrant.objects.create(
                holder=alice, feature=Feature.objects.get(name="webhooks"), source="manual", status="revoked"
            )

    def test_a_feature_row_outlives_its_declaration(self):
        assert set(Feature.objects.values_list("name", flat=True)) >= set(declarations.features)
        with transaction.atomic(), pytest.raises(ProgrammingError, match="Cannot delete"):
            Feature.objects.filter(name="beta").delete()

    def test_a_force_is_whole_or_absent(self, alice):
        with transaction.atomic(), pytest.raises(IntegrityError, match="theme_forced_exactly"):
            UserOverrides.objects.create(holder=alice, theme_forced=True, theme_forced_value="dark")
        with transaction.atomic(), pytest.raises(IntegrityError, match="max_endpoints_forced_exactly"):
            UserOverrides.objects.create(
                holder=alice,
                max_endpoints_forced=True,
                max_endpoints_forced_source="staff",
                max_endpoints_forced_reason="x",
            )


def with_grants_loaded(holder):
    """`holder` as `prefetch_related` of its grants, each with its feature, leaves it - beside another relation
    loaded first."""
    grants = FeatureGrant.objects.select_related("feature").filter(holder=holder)
    groups = holder.groups.all()
    list(grants), list(groups)
    holder._prefetched_objects_cache = {"groups": groups, "grants": grants}
    return holder


class TestErasing:
    def test_a_holders_grants_overrides_and_their_history_go(self, alice, bob):
        grant(alice, "webhooks", source="manual")
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)
        grant(bob, "webhooks", source="manual")

        erase_holder(alice)

        assert list(FeatureGrant.objects.values_list("holder", flat=True)) == [bob.pk]
        assert not UserOverrides.objects.filter(holder=alice).exists()
        assert not UserOverrides.pgh_event_model.objects.filter(holder_id=alice.pk).exists()

    def test_their_history_goes_through_its_append_only_protection(self, alice):
        # The event table refuses a delete of its own - erasing stands aside for it, and only erasing does.
        events = UserOverrides.pgh_event_model
        assert {"append_only", "protect_truncate"} <= {trigger.name for trigger in events._meta.triggers}
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)
        with pytest.raises(ProgrammingError, match="Cannot update or delete rows"), transaction.atomic():
            events.objects.filter(holder_id=alice.pk).delete()

        erase_holder(alice)

        assert not events.objects.filter(holder_id=alice.pk).exists()

    def test_a_project_keeping_no_settings(self, alice, settings):
        grant(alice, "webhooks", source="manual")
        settings.ISIK_FEATURES_OVERRIDES_MODEL = None

        erase_holder(alice)

        assert not FeatureGrant.objects.exists()

    def test_deleting_the_holder_erases_them_with_it(self, alice, bob):
        grant(alice, "webhooks", source="manual")
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)
        grant(bob, "webhooks", source="manual")

        alice.delete()

        assert list(FeatureGrant.objects.values_list("holder", flat=True)) == [bob.pk]
        assert not UserOverrides.objects.exists()
        assert not UserOverrides.pgh_event_model.objects.filter(holder_id=alice.pk).exists()

    def test_a_delete_that_fails_erases_nothing(self, alice):
        grant(alice, "webhooks", source="manual")
        held_by = alice.pk

        with pytest.raises(RuntimeError), transaction.atomic():
            alice.delete()
            raise RuntimeError("What the delete was part of failed.")

        assert FeatureGrant.objects.filter(holder=held_by).exists()

    def test_a_key_declared_protect_refuses_the_holders_delete(self, alice, monkeypatch):
        grant(alice, "webhooks", source="manual")
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)
        monkeypatch.setattr(FeatureGrant._meta.get_field("holder").remote_field, "on_delete", models.PROTECT)

        with pytest.raises(ProtectedError), transaction.atomic():
            alice.delete()

        assert UserOverrides.objects.filter(holder=alice).exists()
        erase_holder(alice)
        alice.delete()
        assert not FeatureGrant.objects.exists()

    def test_only_the_keys_declared_erase_are_erased(self, alice, monkeypatch):
        grant(alice, "webhooks", source="manual")
        force_setting(alice, "theme", "dark", source="staff", reason=REASON)
        monkeypatch.setattr(FeatureGrant._meta.get_field("holder").remote_field, "on_delete", models.DO_NOTHING)

        with pytest.raises(IntegrityError), transaction.atomic():
            alice.delete()
            assert (UserOverrides.objects.exists(), FeatureGrant.objects.exists()) == (False, True)
            connection.check_constraints()


class TestGuards:
    def test_a_guard_needs_its_feature(self, alice, fresh):
        guard = requires_feature("webhooks")

        with pytest.raises(FeatureMissing, match="^This needs the feature webhooks.$"):
            guard(alice)
        grant(alice, "webhooks", source="manual")
        guard(fresh(alice))
        assert "webhooks" in declarations.checked
        assert FeatureMissing.code == "feature_missing"


def test_a_holder_without_overrides_reads_its_defaults(alice, settings, fresh):
    settings.ISIK_FEATURES_OVERRIDES_MODEL = None

    assert effective(fresh(alice), "theme") == Effective("light", "default")
    assert resolution.overrides_of(alice) is None


def test_grants_and_overrides_are_read_where_they_live(alice, settings, fresh):
    entered = []

    class Recorded:
        def __enter__(self):
            entered.append("in")

        def __exit__(self, *exc):
            return False

    isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "IN_HOLDER_SCHEMA": lambda: Recorded()}

    effective(fresh(alice), "theme")

    assert entered == ["in"]


def test_the_command_sweeps(capsys):
    from django.core.management import call_command

    call_command("features", "--sweep")
    call_command("features")

    assert capsys.readouterr().out == "Told 0 boundaries.\n"


def test_the_task_sweeps(monkeypatch):
    assert tasks.sweep_boundaries() is NOTHING_DONE
    assert operations.sweep_boundaries() == 0
    monkeypatch.setattr(operations, "sweep_boundaries", lambda: 2)
    assert tasks.sweep_boundaries() == 2


class TestAFixedValueWithoutTheFeature:
    def test_its_own_value_without_the_feature_and_the_default_with_it(self, alice, bob, fresh):
        assert effective(alice, "max_endpoints") == Effective(0, "feature_missing")

        grant(alice, "webhooks", source="manual")

        assert effective(fresh(alice), "max_endpoints") == Effective(5, "default")
        assert dict(
            EmailUser.objects.filter(pk__in=[alice.pk, bob.pk])
            .annotate(endpoints=effective_expression("max_endpoints"))
            .values_list("username", "endpoints")
        ) == {"alice": 5, "bob": 0}

    def test_staff_set_what_the_holder_may_only_read(self, alice, fresh):
        grant(alice, "webhooks", source="manual")

        set_setting(alice, "max_endpoints", 20)

        assert effective(fresh(alice), "max_endpoints") == Effective(20, "own")
        assert declarations.settings["max_endpoints"].holder_may_change is False


class TestASettingReadOnTheHolder:
    def test_it_reads_what_is_in_force_and_keeps_their_own(self, alice, fresh):
        assert alice.display_name == "Alice"

        force_setting(alice, "display_name", "Account under review", source="staff", reason=REASON)

        assert fresh(alice).display_name == "Account under review"
        alice.save()
        alice.refresh_from_db()
        assert (alice.first_name, alice.display_name) == ("Alice", "Account under review")

        release_setting(alice, "display_name")

        assert fresh(alice).display_name == "Alice"

    def test_setting_it_sets_their_own(self, alice):
        alice.display_name = "Al"
        alice.save()

        assert EmailUser.objects.get(pk=alice.pk).first_name == "Al"

    def test_on_the_class_it_is_the_resolver(self):
        assert isinstance(EmailUser.display_name, resolution.ResolvedSetting)
        assert EmailUser.display_name.name == "display_name"

    def test_never_at_its_own_fields_name(self, monkeypatch):
        monkeypatch.setattr(declarations, "settings", dict(declarations.settings))

        with pytest.raises(
            ImproperlyConfigured,
            match=(
                "^nick resolves as nick, its own value's field - a save would keep a forced value as the holder's "
                "own. Keep the own value in a field of another name.$"
            ),
        ):
            declarations.declare_setting(
                "nick", models.CharField(max_length=9), "", own=declarations.OnHolder("nick", resolved_as="nick")
            )

    def test_nor_at_another_field_of_the_holder(self, monkeypatch):
        clashing = Setting("nick", models.CharField(max_length=9), "", own=declarations.OnHolder("first_name", "email"))
        monkeypatch.setattr(declarations, "settings", {"nick": clashing})

        with pytest.raises(
            ImproperlyConfigured,
            match="^nick resolves as testapp.EmailUser.email, which is a field of its - name another attribute.$",
        ):
            resolution.resolve_on_holder()

    @pytest.mark.parametrize("taken", ["manager_id", "groups"], ids=["a key's column", "a relation"])
    def test_nor_at_any_name_the_holder_answers_for(self, monkeypatch, taken):
        clashing = Setting("nick", models.CharField(max_length=9), "", own=declarations.OnHolder("first_name", taken))
        monkeypatch.setattr(declarations, "settings", {"nick": clashing})

        with pytest.raises(ImproperlyConfigured, match=f"^nick resolves as testapp.EmailUser.{taken}, "):
            resolution.resolve_on_holder()

    def test_each_one_resolved_on_the_holder_is_put_there(self, monkeypatch, alice):
        plain = Setting("plain", models.CharField(max_length=9), "", own=declarations.OnHolder("last_name"))
        nick = Setting("nick", models.CharField(max_length=9), "x", own=declarations.OnHolder("first_name", "nick"))
        monkeypatch.setattr(declarations, "settings", {"plain": plain, "nick": nick})
        monkeypatch.delattr(EmailUser, "nick", raising=False)

        resolution.resolve_on_holder()

        try:
            assert (EmailUser.nick.name, alice.nick) == ("nick", "Alice")
        finally:
            del EmailUser.nick

    def test_a_setting_not_resolved_on_the_holder_puts_nothing_there(self, monkeypatch):
        plain = Setting("nick", models.CharField(max_length=9), "", own=declarations.OnHolder("first_name"))
        monkeypatch.setattr(declarations, "settings", {"nick": plain})

        resolution.resolve_on_holder()

        assert not hasattr(EmailUser, "nick")


class TestWhatAGrantOrARevokeTouches:
    def test_a_grant_another_holder_has_tells_this_one(self, alice, bob, heard):
        grant(bob, "webhooks", source="manual")
        grant(alice, "beta", source="manual")
        heard.clear()

        grant(alice, "webhooks", source="manual")

        assert heard[0] == ("feature", alice.pk, "webhooks", True)

    def test_a_revoke_touches_only_the_holders_own(self, alice, bob, fresh):
        grant(alice, "webhooks", source="manual")
        grant(bob, "webhooks", source="manual")

        assert revoke(alice, "webhooks") == 1
        assert has_feature(fresh(bob), "webhooks")

    def test_a_boundary_before_the_last_sweep_isnt_told_again(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        grant(alice, "beta", source="trial", starts_at=now + timedelta(hours=1))
        sweep_boundaries(now + timedelta(hours=2))
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=3)) == 0
        assert heard == []

    def test_boundaries_at_one_moment_are_each_told(self, alice, heard):
        now = timezone.now()
        sweep_boundaries(now)
        at = now + timedelta(hours=1)
        grant(alice, "beta", source="trial", starts_at=now + timedelta(minutes=30), expires_at=at)
        grant(alice, "webhooks", source="trial", starts_at=at)
        heard.clear()

        assert sweep_boundaries(now + timedelta(hours=2)) == 3
        assert {event for event in heard if event[0] == "feature"} == {
            ("feature", alice.pk, "beta", True),
            ("feature", alice.pk, "beta", False),
            ("feature", alice.pk, "webhooks", True),
        }

    def test_a_default_without_the_feature(self, alice):
        assert effective(alice, "staff_note") == Effective("", "feature_missing")

    def test_the_holder_model_a_project_named_is_kept(self, settings):
        settings.ISIK_FEATURES_HOLDER_MODEL = "testapp.Tag"

        swapping.set_defaults()

        assert settings.ISIK_FEATURES_HOLDER_MODEL == "testapp.Tag"


def test_the_sweep_reads_each_grants_feature_with_it(alice):
    now = timezone.now()
    sweep_boundaries(now)
    grant(alice, "webhooks", source="trial", starts_at=now + timedelta(hours=1))

    with CaptureQueriesContext(connection) as queries:
        assert sweep_boundaries(now + timedelta(days=1)) == 1

    assert [
        query["sql"]
        for query in queries
        if 'FROM "isik_feature_grant"' in query["sql"] and '"isik_feature"."created_at"' in query["sql"]
    ] != []
