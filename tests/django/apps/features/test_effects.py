"""Feature effects: declaring a column, combining plans, adding add-ons, and what a feature's summary says."""

import pytest
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ImproperlyConfigured
from django.core.validators import RegexValidator
from django.db import IntegrityError, connection, models
from django.test.utils import CaptureQueriesContext, isolate_apps
from hypothesis import given
from hypothesis import strategies as st

from isik.django.apps.features import declarations, effects
from isik.django.apps.features.effects import (
    AbstractFeatureEffect,
    Combine,
    effect_field,
    summary,
    summary_for,
    unlocks_anything,
)
from isik.django.apps.features.operations import grant
from isik.django.apps.features.resolution import held_features
from isik.django.apps.features.swapping import get_feature_model
from isik.django.conf import isik_areas
from tests.testapp.feature_settings import EXTRA_STORAGE, WEBHOOKS
from tests.testapp.models import EmailUser, StorageEffect


BASELINE = {"quota_gb": 5, "wait_seconds": 60, "public_links": False, "formats": ["pdf"]}


def feature(name):
    return get_feature_model()._default_manager.get(name=name)


def row(name, **values):
    """The effect row of the feature `name` - the baseline row for None - with `values` set."""
    return StorageEffect.objects.create(feature=None if name is None else feature(name), **values)


class TestAColumn:
    @pytest.mark.parametrize(
        "field",
        [models.IntegerField(default=1), models.IntegerField(db_default=1)],
        ids=["default", "db_default"],
    )
    def test_takes_its_baseline_as_baseline_not_as_a_default(self, field):
        with pytest.raises(ImproperlyConfigured) as refused:
            effect_field(field, baseline=1, combine=Combine.MAX)

        assert str(refused.value) == "An effect's column takes its baseline as baseline=, not as a default."

    @pytest.mark.parametrize(
        ("field", "combine", "named"),
        [
            (models.IntegerField(), Combine.ANY, "ANY can't combine a IntegerField"),
            (models.IntegerField(), Combine.UNION, "UNION can't combine a IntegerField"),
            (models.BooleanField(), Combine.MAX, "MAX can't combine a BooleanField"),
            (ArrayField(models.IntegerField()), Combine.MIN, "MIN can't combine a ArrayField"),
        ],
    )
    def test_is_combined_only_as_its_kind_allows(self, field, combine, named):
        with pytest.raises(ImproperlyConfigured) as refused:
            effect_field(field, baseline=None, combine=combine)

        assert str(refused.value) == f"{named}."

    @pytest.mark.parametrize(
        ("field", "combine", "baseline"),
        [
            (models.IntegerField(), Combine.MAX, 1),
            (models.IntegerField(), Combine.MIN, 1),
            (models.BooleanField(), Combine.ANY, True),
            (ArrayField(models.IntegerField()), Combine.UNION, [1]),
        ],
    )
    def test_kept_with_what_combines_it(self, field, combine, baseline):
        made = effect_field(field, baseline=baseline, combine=combine)

        assert made is field
        assert (made.baseline, made.combine, made.null, made.blank) == (baseline, combine, True, True)

    @pytest.mark.parametrize("baseline", [-1, None, "many"])
    def test_needs_a_baseline_of_its_own_type(self, baseline):
        with pytest.raises(ImproperlyConfigured, match=f"^The baseline {baseline!r} isn't a value of the column: "):
            effect_field(models.PositiveIntegerField(), baseline=baseline, combine=Combine.MAX)

    def test_names_everything_wrong_with_a_baseline(self):
        field = models.CharField(max_length=1, validators=[RegexValidator("^x")])

        with pytest.raises(ImproperlyConfigured) as refused:
            effect_field(field, baseline="ab", combine=Combine.MAX)

        assert str(refused.value) == (
            "The baseline 'ab' isn't a value of the column: Enter a valid value. "
            "Ensure this value has at most 1 character (it has 2)."
        )


class TestTheRegistry:
    def test_has_each_concrete_effect_by_label(self):
        assert effects.effects == {"testapp.storageeffect": StorageEffect}

    @isolate_apps("tests.testapp")
    def test_leaves_out_an_abstract_or_a_proxy_one(self, monkeypatch):
        monkeypatch.setattr(effects, "effects", {})

        class Abstract(AbstractFeatureEffect):
            class Meta:
                abstract = True
                app_label = "testapp"

        class Proxied(StorageEffect):
            class Meta:
                proxy = True
                app_label = "testapp"

        assert effects.effects == {}

    def test_lists_a_models_columns_in_order(self):
        assert [field.name for field in StorageEffect.effect_fields()] == list(BASELINE)


@pytest.mark.django_db
class TestARow:
    def test_one_a_feature_and_one_baseline(self):
        row("webhooks", quota_gb=1)
        row(None, quota_gb=1)

        with pytest.raises(IntegrityError):
            row(None, quota_gb=2)

    def test_sets_only_the_columns_it_gives(self):
        given = row("webhooks", quota_gb=100, public_links=False)

        assert given.sets() == {"quota_gb": 100, "public_links": False}

    @pytest.mark.parametrize(
        "by", [str, lambda name: declarations.features[name], feature], ids=["name", "declared", "row"]
    )
    def test_is_found_by_its_features_name_declaration_or_row(self, by):
        given = row("webhooks", quota_gb=100)
        row(None, quota_gb=7)

        assert StorageEffect.row_of(by("webhooks")) == given
        assert StorageEffect.for_feature(by("webhooks")) == {"quota_gb": 100}

    def test_of_no_feature_is_the_baseline_row(self):
        baseline = row(None, quota_gb=7)
        row("webhooks", quota_gb=100)

        assert StorageEffect.row_of(None) == baseline
        assert StorageEffect.for_feature(None) == {"quota_gb": 7}

    def test_a_feature_without_one_sets_nothing(self):
        assert StorageEffect.row_of("webhooks") is None
        assert StorageEffect.for_feature("webhooks") == {}


@pytest.mark.django_db
class TestAHoldersValues:
    def held(self, holder, *names, source="manual"):
        for name in names:
            grant(holder, name, source=source)
        return EmailUser.objects.get(pk=holder.pk)

    def test_holding_nothing_are_the_baselines(self, alice):
        assert StorageEffect.for_holder(alice) == BASELINE

    def test_the_baseline_row_changes_the_baselines_it_sets(self, alice):
        row(None, quota_gb=7)

        assert StorageEffect.for_holder(alice) == {**BASELINE, "quota_gb": 7}

    def test_a_plan_sets_its_columns_and_the_baseline_the_rest(self, alice):
        row(None, wait_seconds=30)
        row("webhooks", quota_gb=100)

        assert StorageEffect.for_holder(self.held(alice, "webhooks")) == {
            **BASELINE,
            "quota_gb": 100,
            "wait_seconds": 30,
        }

    def test_a_plan_may_lower_a_value(self, alice):
        row("webhooks", quota_gb=1, public_links=False)
        row(None, public_links=True)

        assert StorageEffect.for_holder(self.held(alice, "webhooks")) == {**BASELINE, "quota_gb": 1}

    def test_plans_combine_column_by_column(self, alice):
        row("webhooks", quota_gb=100, wait_seconds=30, public_links=False, formats=["docx", "pdf"])
        row("beta", quota_gb=200, wait_seconds=45, public_links=True, formats=["md"])

        assert StorageEffect.for_holder(self.held(alice, "webhooks", "beta")) == {
            "quota_gb": 200,
            "wait_seconds": 30,
            "public_links": True,
            "formats": ["docx", "pdf", "md"],
        }

    def test_an_add_on_adds_to_its_holders_plans(self, alice):
        row("webhooks", quota_gb=100, formats=["docx"])
        row("extra_storage", quota_gb=50, wait_seconds=10, public_links=True, formats=["zip", "docx"])

        assert StorageEffect.for_holder(self.held(alice, "webhooks", "extra_storage")) == {
            "quota_gb": 150,
            # A delta even on a MIN column.
            "wait_seconds": 70,
            "public_links": True,
            "formats": ["docx", "zip"],
        }

    def test_an_add_on_adds_to_the_baseline_too(self, alice):
        row("extra_storage", quota_gb=50)

        assert StorageEffect.for_holder(self.held(alice, "extra_storage")) == {**BASELINE, "quota_gb": 55}

    def test_reads_its_rows_features_with_them(self, alice):
        row("webhooks", quota_gb=100)
        row("beta", quota_gb=200)
        holder = self.held(alice, "webhooks", "beta")
        held_features(holder)

        with CaptureQueriesContext(connection) as queries:
            StorageEffect.for_holder(holder)

        assert len(queries) == 1

    def test_two_grants_of_an_add_on_count_once(self, alice):
        row("extra_storage", quota_gb=50)
        grant(alice, "extra_storage", source="trial")

        assert StorageEffect.for_holder(self.held(alice, "extra_storage", source="subscription"))["quota_gb"] == 55

    def test_a_holder_holding_every_feature_gets_every_plan_and_no_add_on(self, alice, settings):
        isik_areas(settings).FEATURES = {**isik_areas(settings).FEATURES, "HOLDS_EVERY_FEATURE": "is_staff"}
        EmailUser.objects.filter(pk=alice.pk).update(is_staff=True)
        row("webhooks", quota_gb=100)
        row("beta", quota_gb=200)
        row("extra_storage", quota_gb=50)

        assert StorageEffect.for_holder(EmailUser.objects.get(pk=alice.pk))["quota_gb"] == 200


# Rows as plain instances - resolve() reads only their columns, so the rules are checked without a database.
values = st.fixed_dictionaries(
    {},
    optional={
        "quota_gb": st.integers(0, 1000),
        "wait_seconds": st.integers(0, 1000),
        "public_links": st.booleans(),
        "formats": st.lists(st.sampled_from(["pdf", "docx", "md", "zip"]), max_size=3),
    },
)


@given(plans=st.lists(values, max_size=4), add_ons=st.lists(values, max_size=3), baseline=st.none() | values)
def test_the_rules_hold_for_any_rows(plans, add_ons, baseline):
    resolved = StorageEffect.resolve(
        [StorageEffect(**each) for each in plans],
        [StorageEffect(**each) for each in add_ons],
        None if baseline is None else StorageEffect(**baseline),
    )

    for name, combine in [("quota_gb", max), ("wait_seconds", min), ("public_links", any)]:
        given_ = [each[name] for each in plans if name in each]
        expected = combine(given_) if given_ else (baseline or {}).get(name, BASELINE[name])
        for each in add_ons:
            if name in each:
                expected = expected or each[name] if name == "public_links" else expected + each[name]
        assert resolved[name] == expected
    expected = []
    given_ = [each["formats"] for each in plans if "formats" in each]
    lists = given_ or [(baseline or {}).get("formats", BASELINE["formats"])]
    for item in [item for items in [*lists, *(each.get("formats", []) for each in add_ons)] for item in items]:
        if item not in expected:
            expected.append(item)
    assert resolved["formats"] == expected


@pytest.mark.django_db
class TestASummary:
    def test_of_a_plan_gives_every_column_as_holding_it_alone_does(self):
        row(None, wait_seconds=30)
        row("webhooks", quota_gb=100)

        assert summary(WEBHOOKS) == {
            "effects": {
                "testapp.storageeffect": {
                    "label": "storage effect",
                    "fields": {
                        "quota_gb": "quota",
                        "wait_seconds": "wait",
                        "public_links": "links",
                        "formats": "formats",
                    },
                    "changed": ["quota_gb"],
                    "values": {**BASELINE, "quota_gb": 100, "wait_seconds": 30},
                }
            },
            "settings": ["max_endpoints"],
            "unlocks": [],
        }

    def test_of_an_add_on_gives_what_it_adds(self):
        row("extra_storage", quota_gb=50)

        listed = summary(feature("extra_storage"))

        assert listed["effects"]["testapp.storageeffect"]["values"] == {"quota_gb": 50}
        assert (listed["settings"], listed["unlocks"]) == ([], ["Priority uploads"])

    def test_leaves_out_an_effect_it_has_no_row_in_unless_complete(self):
        assert summary("webhooks")["effects"] == {}
        assert summary("webhooks", complete=True)["effects"]["testapp.storageeffect"]["values"] == BASELINE
        assert summary(EXTRA_STORAGE, complete=True)["effects"]["testapp.storageeffect"]["changed"] == []
        assert summary(EXTRA_STORAGE, complete=True)["effects"]["testapp.storageeffect"]["values"] == {}

    def test_goes_on_past_an_effect_it_has_no_row_in(self, monkeypatch):
        class Untouched:
            @classmethod
            def row_of(cls, feature):
                return None

        monkeypatch.setattr(effects, "effects", {"first.untouched": Untouched, "testapp.storageeffect": StorageEffect})
        row("webhooks", quota_gb=100)

        assert list(summary("webhooks")["effects"]) == ["testapp.storageeffect"]

    def test_of_a_feature_no_longer_declared_unlocks_nothing_in_code(self):
        assert summary("gone") == {"effects": {}, "settings": [], "unlocks": []}

    def test_for_a_holder_gives_every_effects_values(self, alice):
        row("webhooks", quota_gb=100)
        grant(alice, "webhooks", source="manual")

        assert summary_for(EmailUser.objects.get(pk=alice.pk)) == {
            "testapp.storageeffect": {
                "label": "storage effect",
                "fields": {"quota_gb": "quota", "wait_seconds": "wait", "public_links": "links", "formats": "formats"},
                "values": {**BASELINE, "quota_gb": 100},
            }
        }


@pytest.mark.django_db
class TestUnlockingAnything:
    @pytest.mark.parametrize("name", ["seats", "beta", "extra_storage"], ids=["a setting", "checked", "unlocks"])
    def test_by_a_setting_a_check_or_what_it_declares(self, name):
        assert unlocks_anything(name) is True

    def test_by_an_effect_row(self, monkeypatch):
        monkeypatch.setitem(declarations.features, "bare", declarations.FeatureName("bare"))
        get_feature_model()._default_manager.create(name="bare")
        assert unlocks_anything("bare") is False

        row("bare", quota_gb=1)

        assert unlocks_anything(feature("bare")) is True

    def test_not_by_a_name_declared_nowhere(self):
        assert unlocks_anything("gone") is False


class TestDeclaringAFeature:
    @pytest.fixture(autouse=True)
    def declared(self, monkeypatch):
        monkeypatch.setattr(declarations, "features", dict(declarations.features))

    def test_is_a_plan_unlocking_nothing_in_code_unless_it_says(self):
        plain = declarations.declare_feature("plain")

        assert (plain.adds, plain.unlocks) == (False, ())

    def test_says_it_adds_and_what_it_unlocks_in_code(self):
        more = declarations.declare_feature("more", adds=True, unlocks=["Priority support"])

        assert (more.adds, more.unlocks) == (True, ("Priority support",))
