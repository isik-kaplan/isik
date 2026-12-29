"""isik's own system checks."""

import types

import pgtrigger
import pytest
from django.apps import apps
from django.core.checks import Error
from django.core.checks import Warning as CheckWarning

from isik.django.apps.common import checks, exemptions
from isik.django.apps.common.checks import (
    Check,
    CheckOption,
    Name,
    Severity,
    every_validator_says_whether_it_can_hold_at_the_column,
)
from isik.django.apps.common.db import conditions, constraints, documentation, names
from isik.django.apps.common.db import history as db_history
from isik.django.apps.common.db import models as db_models
from isik.django.apps.common.db import triggers as db_triggers
from isik.django.apps.common.db.history import EditableHistory
from isik.django.apps.common.db.triggers import ProtectTruncate
from isik.django.apps.common.project import project_app_configs
from isik.django.conf import isik_areas
from isik.django.drf.serializers import flattened_singleton_related
from isik.django.drf.viewsets import preconditions
from tests.testapp.models import TimestampedNote, Widget


def test_a_project_that_answers_for_every_validator_reports_nothing():
    assert every_validator_says_whether_it_can_hold_at_the_column(app_configs=None) == []


def test_an_unanswered_validator_is_an_error_naming_it(monkeypatch):
    monkeypatch.setattr(constraints, "unclassified_validators", lambda: ["app.Thing.note (unanswered)"])

    (error,) = every_validator_says_whether_it_can_hold_at_the_column(app_configs=None)

    assert error.id == "isik.E001"
    assert error.msg == ("Validators do not say whether they can hold at the column: app.Thing.note (unanswered)")
    assert error.hint == (
        "Give the class an `as_condition`, decorate it with `no_database_form(reason)`, or "
        "wrap the instance in `python_only_validator(validator, reason=...)`."
    )


def test_every_unanswered_validator_is_named(monkeypatch):
    """One line per validator, because the first is rarely the only one and a check that names one
    of five is four more runs."""
    monkeypatch.setattr(constraints, "unclassified_validators", lambda: ["a.B.c (one)", "a.B.d (two)"])

    (error,) = every_validator_says_whether_it_can_hold_at_the_column(app_configs=None)

    assert error.msg.endswith("a.B.c (one), a.B.d (two)")


URLS = "tests.django.apps.common.check_urls"


class TestTheSettings:
    def test_every_check_is_on_by_default(self, settings):
        isik_areas(settings).CHECKS = None

        assert checks.check_options(Check.IDEMPOTENCY) == {
            CheckOption.ENABLED: True,
            CheckOption.SEVERITY: None,
            CheckOption.URLCONFS: None,
            CheckOption.APPS: None,
            CheckOption.INHERITED_FROM_LIBRARIES: True,
            CheckOption.NAMES: frozenset(Name),
        }

    def test_a_checks_entry_overrides_the_defaults(self, settings):
        isik_areas(settings).CHECKS = {Check.IDEMPOTENCY: {CheckOption.URLCONFS: [URLS]}}

        assert checks.check_options(Check.IDEMPOTENCY)[CheckOption.URLCONFS] == [URLS]
        assert checks.check_options(Check.IDEMPOTENCY)[CheckOption.ENABLED] is True

    def test_the_defaults_are_never_handed_out_to_be_changed(self, settings):
        isik_areas(settings).CHECKS = None

        checks.check_options(Check.IDEMPOTENCY)[CheckOption.ENABLED] = False

        assert checks.check_options(Check.IDEMPOTENCY)[CheckOption.ENABLED] is True

    def test_an_entry_that_isnt_a_dict_is_ignored_here_and_reported(self, settings):
        isik_areas(settings).CHECKS = {Check.IDEMPOTENCY: False}

        assert checks.check_options(Check.IDEMPOTENCY)[CheckOption.ENABLED] is True

    def test_a_string_key_is_ignored_here_and_reported(self, settings):
        isik_areas(settings).CHECKS = {"idempotency": {CheckOption.ENABLED: False}}

        assert checks.check_options(Check.IDEMPOTENCY)[CheckOption.ENABLED] is True

    def test_turned_off_it_reports_nothing(self, settings, monkeypatch):
        monkeypatch.setattr(constraints, "unclassified_validators", lambda: ["a.B.c (one)"])
        isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.ENABLED: False}}

        assert every_validator_says_whether_it_can_hold_at_the_column(app_configs=None) == []

    def test_a_severity_changes_the_messages_kind_and_keeps_the_rest(self, settings, monkeypatch):
        monkeypatch.setattr(constraints, "unclassified_validators", lambda: ["a.B.c (one)"])
        isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.SEVERITY: Severity.WARNING}}

        (message,) = every_validator_says_whether_it_can_hold_at_the_column(app_configs=None)

        assert type(message) is CheckWarning
        assert (message.id, message.msg) == (
            "isik.E001",
            "Validators do not say whether they can hold at the column: a.B.c (one)",
        )
        assert message.hint.startswith("Give the class")

    def test_an_error_severity_makes_a_warning_an_error(self, settings, monkeypatch):
        isik_areas(settings).CHECKS = {Check.PRECONDITION_OPTIONS: {CheckOption.SEVERITY: Severity.ERROR}}
        monkeypatch.setattr(preconditions, "precondition_option_problems", lambda urlconf: [])
        monkeypatch.setattr(preconditions, "precondition_option_warnings", lambda urlconf: ["undone"])

        (message,) = checks.every_precondition_view_has_options_that_make_sense(app_configs=None)

        assert (type(message), message.id) == (Error, "isik.W001")

    def test_a_severity_written_as_a_string_leaves_the_checks_own(self, settings, monkeypatch):
        monkeypatch.setattr(constraints, "unclassified_validators", lambda: ["a.B.c (one)"])
        isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.SEVERITY: "warning"}}

        (message,) = every_validator_says_whether_it_can_hold_at_the_column(app_configs=None)

        assert type(message) is Error

    def test_the_enums_values(self):
        assert [check.value for check in Check] == [
            "validators",
            "concurrency_tokens",
            "precondition_options",
            "relation_locks",
            "version_reads",
            "idempotency",
            "singletons",
            "preconditions",
            "history_indexes",
            "exemptions",
            "documentation",
            "not_atomic",
            "kept_field_conditions",
            "notifications",
            "truncate_protection",
            "labels",
            "features",
            "identifiers",
            "declared_names",
            "meta_inheritance",
            "constraint_messages",
            "scoped_keys",
            "choice_rules",
            "sync",
            "inbound",
            "accounts",
            "append_only_history",
            "scheduling",
            "rich_text",
            "scheduled_task_descriptions",
            "permissions",
            "billing",
            "exports",
            "references",
            "tasks",
            "hashed_history",
        ]
        assert [option.value for option in CheckOption] == [
            "enabled",
            "severity",
            "urlconfs",
            "apps",
            "inherited_from_libraries",
            "names",
        ]
        assert [name.value for name in Name] == [
            "table",
            "index",
            "related_name",
            "related_query_name",
            "through_table",
            "through_model",
            "verbose_name",
        ]
        assert [severity.value for severity in Severity] == ["error", "warning"]

    def test_a_string_is_no_member(self):
        assert "idempotency" != Check.IDEMPOTENCY
        assert "warning" != Severity.WARNING


class TestTheSettingsCheck:
    HINT = "See isik.django.apps.common.checks."

    def messages(self):
        return [(type(message), message.id, message.msg) for message in checks.isik_checks_are_configured(None)]

    def errors(self):
        found = checks.isik_checks_are_configured(None)
        assert {message.hint for message in found if message.id == "isik.E012"} <= {self.HINT}
        return [message.msg for message in found if message.id == "isik.E012"]

    def test_none_is_fine(self, settings):
        isik_areas(settings).CHECKS = None

        assert self.messages() == []

    def test_every_option_of_every_check_is_fine(self, settings):
        settings.ROOT_URLCONF = URLS
        isik_areas(settings).CHECKS = {
            Check.IDEMPOTENCY: {
                CheckOption.ENABLED: True,
                CheckOption.SEVERITY: Severity.WARNING,
                CheckOption.URLCONFS: [URLS],
            },
            Check.DOCUMENTATION: {CheckOption.APPS: ["testapp"], CheckOption.INHERITED_FROM_LIBRARIES: False},
        }

        assert self.messages() == []

    def test_not_a_dict(self, settings):
        isik_areas(settings).CHECKS = [Check.IDEMPOTENCY]

        assert self.messages() == [
            (Error, "isik.E012", "ISIK['DJANGO']['CHECKS'] is [<Check.IDEMPOTENCY: 'idempotency'>], not a dict.")
        ]

    @pytest.mark.parametrize("written", ["idempotency", "IDEMPOTENCY"])
    def test_a_check_named_by_a_string(self, settings, written):
        isik_areas(settings).CHECKS = {written: {}}

        assert self.errors() == [f"ISIK['DJANGO']['CHECKS'] names {written!r} as a string - write Check.IDEMPOTENCY."]

    def test_something_that_isnt_a_check(self, settings):
        isik_areas(settings).CHECKS = {"idempotence": {}}

        assert self.errors() == [
            "ISIK['DJANGO']['CHECKS'] names 'idempotence', which isn't a Check: Check.VALIDATORS, "
            "Check.CONCURRENCY_TOKENS, "
            "Check.PRECONDITION_OPTIONS, Check.RELATION_LOCKS, Check.VERSION_READS, Check.IDEMPOTENCY, "
            "Check.SINGLETONS, Check.PRECONDITIONS, Check.HISTORY_INDEXES, Check.EXEMPTIONS, Check.DOCUMENTATION, "
            "Check.NOT_ATOMIC, Check.KEPT_FIELD_CONDITIONS, Check.NOTIFICATIONS, Check.TRUNCATE_PROTECTION, "
            "Check.LABELS, Check.FEATURES, Check.IDENTIFIERS, Check.DECLARED_NAMES, Check.META_INHERITANCE, "
            "Check.CONSTRAINT_MESSAGES, Check.SCOPED_KEYS, Check.CHOICE_RULES, Check.SYNC, Check.INBOUND, "
            "Check.ACCOUNTS, Check.APPEND_ONLY_HISTORY, Check.SCHEDULING, Check.RICH_TEXT, "
            "Check.SCHEDULED_TASK_DESCRIPTIONS, Check.PERMISSIONS, Check.BILLING, Check.EXPORTS, Check.REFERENCES, "
            "Check.TASKS, Check.HASHED_HISTORY."
        ]

    def test_an_entry_not_a_dict(self, settings):
        isik_areas(settings).CHECKS = {Check.IDEMPOTENCY: False}

        assert self.errors() == ["ISIK['DJANGO']['CHECKS'][Check.IDEMPOTENCY] is False, not a dict."]

    def test_an_option_named_by_a_string(self, settings):
        isik_areas(settings).CHECKS = {Check.IDEMPOTENCY: {"urlconfs": [URLS], 3: True}}

        assert self.errors() == [
            "ISIK['DJANGO']['CHECKS'][Check.IDEMPOTENCY] names 'urlconfs' as a string - write CheckOption.URLCONFS.",
            "ISIK['DJANGO']['CHECKS'][Check.IDEMPOTENCY] names 3, which isn't a CheckOption: CheckOption.ENABLED, "
            "CheckOption.SEVERITY, CheckOption.URLCONFS, CheckOption.APPS, "
            "CheckOption.INHERITED_FROM_LIBRARIES, CheckOption.NAMES.",
        ]

    def test_an_option_the_check_doesnt_take(self, settings):
        isik_areas(settings).CHECKS = {
            Check.VALIDATORS: {CheckOption.URLCONFS: [URLS], CheckOption.APPS: []},
            Check.IDEMPOTENCY: {CheckOption.APPS: []},
        }

        assert self.errors() == [
            "ISIK['DJANGO']['CHECKS'][Check.VALIDATORS] has CheckOption.URLCONFS - it takes CheckOption.ENABLED, "
            "CheckOption.SEVERITY.",
            "ISIK['DJANGO']['CHECKS'][Check.VALIDATORS] has CheckOption.APPS - it takes CheckOption.ENABLED, "
            "CheckOption.SEVERITY.",
            "ISIK['DJANGO']['CHECKS'][Check.IDEMPOTENCY] has CheckOption.APPS - it takes CheckOption.ENABLED, "
            "CheckOption.SEVERITY, CheckOption.URLCONFS.",
        ]

    @pytest.mark.parametrize("written", ["warning", "WARNING"])
    def test_a_severity_written_as_a_string(self, settings, written):
        isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.SEVERITY: written}}

        assert self.errors() == [
            f"ISIK['DJANGO']['CHECKS'][Check.VALIDATORS]'s severity is {written!r} - write Severity.WARNING."
        ]

    def test_a_severity_there_isnt(self, settings):
        isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.SEVERITY: "loud"}}

        assert self.errors() == [
            "ISIK['DJANGO']['CHECKS'][Check.VALIDATORS]'s severity is 'loud' - write Severity.ERROR, Severity.WARNING."
        ]

    def test_a_severity_of_another_type(self, settings):
        isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.SEVERITY: 2}}

        assert self.errors() == [
            "ISIK['DJANGO']['CHECKS'][Check.VALIDATORS]'s severity is 2 - write Severity.ERROR, Severity.WARNING."
        ]

    def test_urlconfs_leaving_a_served_one_out_is_a_warning(self, settings):
        settings.ROOT_URLCONF = URLS
        isik_areas(settings).CHECKS = {
            Check.IDEMPOTENCY: {CheckOption.URLCONFS: ["tests.django.drf.preconditions.urls"]}
        }

        ((kind, id, msg),) = self.messages()

        assert (kind, id) == (CheckWarning, "isik.W003")
        assert msg == f"ISIK['DJANGO']['CHECKS'][Check.IDEMPOTENCY] leaves served urlconfs unchecked: {URLS}."
        assert checks.isik_checks_are_configured(None)[0].hint == (
            "Leave out CheckOption.URLCONFS to check every urlconf the project serves."
        )

    def test_a_check_turned_off_leaves_nothing_unchecked(self, settings):
        settings.ROOT_URLCONF = URLS
        isik_areas(settings).CHECKS = {
            Check.IDEMPOTENCY: {
                CheckOption.ENABLED: False,
                CheckOption.URLCONFS: ["tests.django.drf.preconditions.urls"],
            }
        }

        assert self.messages() == []

    def test_errors_come_before_warnings(self, settings):
        settings.ROOT_URLCONF = URLS
        isik_areas(settings).CHECKS = {
            Check.IDEMPOTENCY: {CheckOption.URLCONFS: ["tests.django.drf.preconditions.urls"]},
            Check.VALIDATORS: {CheckOption.SEVERITY: "loud"},
        }

        assert [id for _kind, id, _msg in self.messages()] == ["isik.E012", "isik.W003"]


class TestTheCoverageChecks:
    @pytest.fixture(autouse=True)
    def routed(self, settings):
        settings.ROOT_URLCONF = URLS

    def test_each_write_not_honoring_an_idempotency_key_once(self):
        errors = checks.every_routed_write_honors_an_idempotency_key(app_configs=None)

        assert [(error.id, error.msg) for error in errors] == [
            ("isik.E005", "UnguardedViewSet.create answers POST without honoring an Idempotency-Key."),
            ("isik.E005", "UnguardedViewSet.update answers PUT without honoring an Idempotency-Key."),
            ("isik.E005", "UnguardedViewSet.partial_update answers PATCH without honoring an Idempotency-Key."),
            ("isik.E005", "UnguardedViewSet.destroy answers DELETE without honoring an Idempotency-Key."),
            ("isik.E005", "PlainCreateView answers POST without honoring an Idempotency-Key."),
        ]
        assert errors[0].hint == (
            "Add IdempotencyMixin (BaseModelViewSet has it) with the method in idempotent_methods, or exempt the "
            "action in idempotency_exempt_actions."
        )

    def test_each_write_to_one_object_not_asking_if_match_once(self):
        errors = checks.every_routed_write_to_one_object_asks_if_match(app_configs=None)

        assert [(error.id, error.msg) for error in errors] == [
            ("isik.E007", "UnguardedViewSet.update answers PUT without asking If-Match."),
            ("isik.E007", "UnguardedViewSet.partial_update answers PATCH without asking If-Match."),
            ("isik.E007", "UnguardedViewSet.destroy answers DELETE without asking If-Match."),
        ]
        assert errors[0].hint == (
            "Add PreconditionMixin (BaseModelViewSet has it) with the method in precondition_methods, or exempt "
            "the action in precondition_exempt_actions."
        )

    def test_an_api_view_is_named_by_its_class(self, settings):
        settings.ROOT_URLCONF = "tests.django.apps.idempotency.urls"

        messages = [error.msg for error in checks.every_routed_write_to_one_object_asks_if_match(app_configs=None)]

        assert "CreateWidgetView answers" not in " ".join(messages)
        assert any(message.startswith("WidgetViewSet.update") for message in messages)

    def test_each_view_outside_the_transaction_without_a_reason(self):
        (error,) = checks.every_view_outside_the_transaction_says_why(app_configs=None)

        assert error.id == "isik.E011"
        assert error.msg == (
            "leaves_silently (leaves-silently/) is served outside a transaction without saying why - decorate it "
            "with not_atomic(reason) instead of transaction.non_atomic_requests."
        )
        assert error.hint == "See not_atomic() (isik.django.apps.common.atomic)."

    def test_told_to_check_another_urlconf_it_checks_that(self, settings):
        elsewhere = {CheckOption.URLCONFS: ["tests.django.drf.preconditions.urls"]}
        isik_areas(settings).CHECKS = {
            Check.IDEMPOTENCY: elsewhere,
            Check.PRECONDITIONS: elsewhere,
            Check.NOT_ATOMIC: elsewhere,
        }

        assert not any("UnguardedViewSet" in error.msg for error in self.view_errors())
        assert checks.every_view_outside_the_transaction_says_why(app_configs=None) == []

    def view_errors(self):
        return [
            *checks.every_routed_write_honors_an_idempotency_key(app_configs=None),
            *checks.every_routed_write_to_one_object_asks_if_match(app_configs=None),
        ]

    @pytest.mark.parametrize(
        "check",
        [
            "every_routed_write_honors_an_idempotency_key",
            "every_routed_write_to_one_object_asks_if_match",
            "every_view_outside_the_transaction_says_why",
            "every_flattened_singleton_is_proven",
            "every_guarded_write_has_a_version_to_read",
            "every_precondition_view_has_options_that_make_sense",
        ],
    )
    def test_says_nothing_without_drf(self, monkeypatch, check):
        monkeypatch.setattr(apps, "is_installed", lambda name: name != "rest_framework")

        assert getattr(checks, check)(app_configs=None) == []


class TestTheSingletonCheck:
    def test_reports_each_problem(self, monkeypatch):
        monkeypatch.setattr(flattened_singleton_related, "singleton_related_problems", lambda: ["one", "two"])

        errors = checks.every_flattened_singleton_is_proven(app_configs=None)

        assert [(error.id, error.msg) for error in errors] == [("isik.E006", "one"), ("isik.E006", "two")]
        assert errors[0].hint == "See FlattenedSingletonRelatedMixin (isik.django.drf.serializers)."


class TestTheHistoryIndexCheck:
    def test_reads_the_projects_own_apps(self, monkeypatch):
        seen = []
        monkeypatch.setattr(db_history, "history_index_problems", lambda configs: seen.append(configs) or ["one"])

        (error,) = checks.every_event_model_indexes_its_streams(app_configs=None)

        assert (error.id, error.msg) == ("isik.E008", "one")
        assert error.hint == "See object_stream_index(table) (isik.django.apps.common.db.history)."
        assert [config.label for config in seen[0]] == ["testapp"]

    def test_reads_the_apps_it_is_told(self, settings, monkeypatch):
        seen = []
        monkeypatch.setattr(db_history, "history_index_problems", lambda configs: seen.append(configs) or [])
        isik_areas(settings).CHECKS = {Check.HISTORY_INDEXES: {CheckOption.APPS: ["isik_common", "testapp"]}}

        checks.every_event_model_indexes_its_streams(app_configs=None)

        assert [config.label for config in seen[0]] == ["isik_common", "testapp"]

    def test_says_nothing_without_pghistory(self, monkeypatch):
        monkeypatch.setattr(apps, "is_installed", lambda name: name != "pghistory")
        monkeypatch.setattr(db_history, "history_index_problems", lambda configs: ["one"])

        assert checks.every_event_model_indexes_its_streams(app_configs=None) == []

    def test_the_test_project_has_every_index(self):
        assert checks.every_event_model_indexes_its_streams(app_configs=None) == []


class TestTheKeptFieldConditionCheck:
    def test_reads_the_projects_own_apps(self, monkeypatch):
        seen = []
        monkeypatch.setattr(
            conditions, "kept_field_condition_problems", lambda configs: seen.append(configs) or ["one", "two"]
        )

        errors = checks.no_trigger_condition_compares_a_kept_field(app_configs=None)

        assert [(error.id, error.msg) for error in errors] == [("isik.E013", "one"), ("isik.E013", "two")]
        assert errors[0].hint == (
            "See AnyChange and its siblings (isik.django.apps.common.db.conditions), which leave them out."
        )
        assert [config.label for config in seen[0]] == ["testapp"]

    def test_reads_the_apps_it_is_told(self, settings, monkeypatch):
        seen = []
        monkeypatch.setattr(conditions, "kept_field_condition_problems", lambda configs: seen.append(configs) or [])
        isik_areas(settings).CHECKS = {Check.KEPT_FIELD_CONDITIONS: {CheckOption.APPS: ["isik_common"]}}

        checks.no_trigger_condition_compares_a_kept_field(app_configs=None)

        assert [config.label for config in seen[0]] == ["isik_common"]

    def test_the_test_project_has_none(self):
        assert checks.no_trigger_condition_compares_a_kept_field(app_configs=None) == []


class TestTheExemptionsCheck:
    def test_names_each_exemption_loading_missed(self, monkeypatch):
        urlconfs = []
        monkeypatch.setattr(
            exemptions, "unseen_project_exemptions", lambda urlconf: urlconfs.append(urlconf) or [("a.py", 3, "Skip")]
        )
        monkeypatch.setattr(exemptions, "unimported_project_exemption_types", lambda urlconf: [("b.py", 7, "NoX")])

        errors = checks.every_exemption_is_seen(app_configs=None)

        assert [(error.id, error.msg) for error in errors] == [
            ("isik.E009", "a.py:3 makes an exemption through Skip that loading the project didn't."),
            ("isik.E009", "b.py:7 declares NoX, which loading the project didn't import."),
        ]
        assert errors[0].hint == "Make it where loading the project runs it - see manage.py exemptions."
        assert urlconfs == [None]

    def test_the_test_project_has_none(self, settings):
        settings.ROOT_URLCONF = URLS

        assert checks.every_exemption_is_seen(app_configs=None) == []


class TestTheDocumentationCheck:
    def test_reads_the_projects_own_apps_and_every_field_a_library_declares(self, monkeypatch):
        seen = []
        monkeypatch.setattr(
            documentation,
            "documentation_problems",
            lambda configs, inherited_from_libraries: seen.append((configs, inherited_from_libraries)) or ["one"],
        )

        (error,) = checks.every_field_says_what_it_holds(app_configs=None)

        assert (error.id, error.msg) == ("isik.E010", "one")
        assert error.hint == (
            "A field a library's abstract base declares is described with redeclare() "
            "(isik.django.apps.common.db); ISIK['DJANGO']['CHECKS'][Check.DOCUMENTATION] says which fields are "
            "checked at all."
        )
        configs, inherited = seen[0]
        assert [config.label for config in configs] == ["testapp"]
        assert inherited is True

    def test_exemption_types_is_no_option_of_it(self, settings):
        isik_areas(settings).CHECKS = {Check.DOCUMENTATION: {"exemption_types": []}}

        (error,) = checks.isik_checks_are_configured(None)

        assert error.id == "isik.E012"
        assert error.msg.startswith(
            "ISIK['DJANGO']['CHECKS'][Check.DOCUMENTATION] names 'exemption_types', which isn't a CheckOption"
        )


def test_project_app_configs_by_label_in_the_order_given():
    assert [config.label for config in project_app_configs(["testapp", "auth"])] == ["testapp", "auth"]


class TestACheckOfIsiks:
    def test_is_registered_with_its_tags_and_runs_with_its_options(self, settings):
        from django.core.checks import Tags, registry

        seen = []

        def made_here(options, **kwargs):
            seen.append((options, kwargs))
            return [Error("message", hint="hint", obj="object", id="tests.E001")]

        check = checks.isik_check(Check.VALIDATORS, Tags.database)(made_here)
        try:
            isik_areas(settings).CHECKS = {Check.VALIDATORS: {CheckOption.SEVERITY: Severity.WARNING}}

            (message,) = check(app_configs=None, databases=["default"])

            assert (type(message), message.msg, message.hint, message.obj, message.id) == (
                CheckWarning,
                "message",
                "hint",
                "object",
                "tests.E001",
            )
            assert seen == [(checks.check_options(Check.VALIDATORS), {"databases": ["default"]})]
            assert check in registry.registry.registered_checks
            assert check.tags == (Tags.database,)
            assert check.__name__ == "made_here"
        finally:
            registry.registry.registered_checks.discard(check)


class TestTheSettingsCheckGoesOn:
    def hints(self):
        return {message.hint for message in checks.isik_checks_are_configured(None) if message.id == "isik.E012"}

    def test_after_an_unknown_check(self, settings):
        isik_areas(settings).CHECKS = {"idempotence": {}, Check.VALIDATORS: {CheckOption.SEVERITY: "loud"}}

        assert [message.id for message in checks.isik_checks_are_configured(None)] == ["isik.E012", "isik.E012"]
        assert self.hints() == {"See isik.django.apps.common.checks."}

    def test_after_an_entry_not_a_dict(self, settings):
        isik_areas(settings).CHECKS = {
            Check.IDEMPOTENCY: False,
            Check.VALIDATORS: {CheckOption.SEVERITY: "loud", CheckOption.APPS: []},
        }

        assert len(checks.isik_checks_are_configured(None)) == 3
        assert self.hints() == {"See isik.django.apps.common.checks."}

    def test_names_every_urlconf_left_unchecked(self, settings, monkeypatch):
        from isik.django.apps.common import urlconfs

        monkeypatch.setattr(
            urlconfs, "project_urlconfs", lambda urlconf=None: ["a", "b", "c"] if urlconf is None else list(urlconf)
        )
        isik_areas(settings).CHECKS = {Check.IDEMPOTENCY: {CheckOption.URLCONFS: ["b"]}}

        (message,) = checks.isik_checks_are_configured(None)

        assert message.msg == "ISIK['DJANGO']['CHECKS'][Check.IDEMPOTENCY] leaves served urlconfs unchecked: a, c."


@pytest.mark.parametrize(
    ("check", "module", "names"),
    [
        ("every_precondition_view_compares_a_token_it_can_trust", preconditions, ["precondition_problems"]),
        (
            "every_precondition_view_has_options_that_make_sense",
            preconditions,
            ["precondition_option_problems", "precondition_option_warnings"],
        ),
        ("every_guarded_write_has_a_version_to_read", preconditions, ["precondition_read_problems"]),
        ("every_exemption_is_seen", exemptions, ["unseen_project_exemptions", "unimported_project_exemption_types"]),
    ],
)
def test_a_check_reads_the_urlconfs_it_is_told(settings, monkeypatch, check, module, names):
    asked = []
    for name in names:
        monkeypatch.setattr(module, name, lambda urlconf, name=name: asked.append((name, urlconf)) or [])
    by_check = {
        "every_precondition_view_compares_a_token_it_can_trust": Check.CONCURRENCY_TOKENS,
        "every_precondition_view_has_options_that_make_sense": Check.PRECONDITION_OPTIONS,
        "every_guarded_write_has_a_version_to_read": Check.VERSION_READS,
        "every_exemption_is_seen": Check.EXEMPTIONS,
    }
    isik_areas(settings).CHECKS = {by_check[check]: {CheckOption.URLCONFS: [URLS]}}

    getattr(checks, check)(app_configs=None)

    assert asked == [(name, [URLS]) for name in names]


def test_the_documentation_check_hands_on_inherited_from_libraries(settings, monkeypatch):
    seen = []
    monkeypatch.setattr(
        documentation,
        "documentation_problems",
        lambda configs, inherited_from_libraries: seen.append(inherited_from_libraries) or [],
    )

    checks.every_field_says_what_it_holds(app_configs=None)
    isik_areas(settings).CHECKS = {Check.DOCUMENTATION: {CheckOption.INHERITED_FROM_LIBRARIES: False}}
    checks.every_field_says_what_it_holds(app_configs=None)

    assert seen == [True, False]
    assert checks.isik_checks_are_configured(None) == []


class TestAppendOnlyHistory:
    APPS = [types.SimpleNamespace(label="testapp")]

    @staticmethod
    def model(name, app_label="testapp", managed=True, proxy=False, tracked=True, **attrs):
        meta = types.SimpleNamespace(app_label=app_label, managed=managed, proxy=proxy, label=f"{app_label}.{name}")
        return type(name, (), {"_meta": meta, "pgh_tracked_model": object() if tracked else None, **attrs})

    def problems(self, monkeypatch, models, *registered):
        monkeypatch.setattr(db_history.apps, "get_models", lambda: models)
        monkeypatch.setattr(db_history.pgtrigger, "registered", lambda: list(registered))
        return db_history.history_append_only_problems(self.APPS)

    @staticmethod
    def trigger(name):
        return types.SimpleNamespace(name=name)

    def test_a_history_that_can_be_edited(self, monkeypatch):
        events = self.model("WidgetEvent")

        assert self.problems(monkeypatch, [events]) == [
            "testapp.WidgetEvent's history can be edited - its table refuses no update, delete or TRUNCATE of its "
            "events. Track it with track_events() or track_history(), or say why with "
            "append_only=EditableHistory(reason=...)."
        ]

    @pytest.mark.parametrize("names", [("append_only",), ("protect_truncate",)])
    def test_refusing_only_one_of_the_two(self, monkeypatch, names):
        events = self.model("WidgetEvent")

        assert len(self.problems(monkeypatch, [events], *((events, self.trigger(name)) for name in names))) == 1

    def test_refusing_both(self, monkeypatch):
        events = self.model("WidgetEvent")
        both = [(events, self.trigger("append_only")), (events, self.trigger("protect_truncate"))]

        assert self.problems(monkeypatch, [events], *both) == []

    def test_another_tables_triggers_dont_count(self, monkeypatch):
        events, other = self.model("WidgetEvent"), self.model("OtherEvent")
        both = [(other, self.trigger("append_only")), (other, self.trigger("protect_truncate"))]

        assert len(self.problems(monkeypatch, [events, other], *both)) == 1

    def test_one_saying_why(self, monkeypatch):
        why = EditableHistory(reason="Backfilled from the old system each night, rows corrected in place.")

        assert self.problems(monkeypatch, [self.model("WidgetEvent", isik_editable_history=why)]) == []

    @pytest.mark.parametrize(
        "options",
        [{"tracked": False}, {"app_label": "elsewhere"}, {"managed": False}, {"proxy": True}],
        ids=["not-an-event-model", "another-app", "unmanaged", "proxy"],
    )
    def test_not_asked_of(self, monkeypatch, options):
        assert self.problems(monkeypatch, [self.model("WidgetEvent", **options)]) == []

    def test_the_test_project_has_none(self):
        assert checks.every_history_is_append_only(app_configs=None) == []

    def test_the_check_reports_them(self, monkeypatch):
        seen = []
        monkeypatch.setattr(db_history, "history_append_only_problems", lambda configs: seen.append(configs) or ["one"])

        errors = checks.every_history_is_append_only(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            ("isik.E030", "one", "See track_history() and EditableHistory (isik.django.apps.common.db).")
        ]
        assert [config.label for config in seen[0]] == ["testapp"]


class TestHashedHistory:
    def test_the_test_project_has_none(self):
        assert checks.every_hashed_history_has_a_key(app_configs=None) == []

    def test_the_check_reports_them(self, monkeypatch):
        seen = []
        monkeypatch.setattr(db_history, "hashed_history_problems", lambda configs: seen.append(configs) or ["one"])

        errors = checks.every_hashed_history_has_a_key(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            ("isik.E039", "one", "See track_history(hashed=...) (isik.django.apps.common.db).")
        ]
        assert [config.label for config in seen[0]] == ["testapp"]


class TestTruncateProtection:
    APPS = [types.SimpleNamespace(label="testapp")]

    def problems(self, monkeypatch, *registered):
        monkeypatch.setattr(db_triggers.pgtrigger, "registered", lambda: list(registered))
        return db_triggers.truncate_protection_problems(self.APPS)

    def test_a_table_refusing_a_delete_and_not_a_truncate(self, monkeypatch):
        refusing = pgtrigger.Protect(name="no_delete", operation=pgtrigger.Update | pgtrigger.Delete)

        assert self.problems(monkeypatch, (Widget, refusing)) == [
            "testapp.Widget refuses deleting its rows with no_delete, and nothing refuses a TRUNCATE, which empties "
            "its table at once - add ProtectTruncate beside it."
        ]

    def test_its_twin_answers_it(self, monkeypatch):
        refusing = pgtrigger.Protect(name="no_delete", operation=pgtrigger.Delete)

        assert self.problems(monkeypatch, (Widget, refusing), (Widget, ProtectTruncate(name="no_truncate"))) == []

    def test_a_twin_on_another_table_doesnt(self, monkeypatch):
        refusing = pgtrigger.Protect(name="no_delete", operation=pgtrigger.Delete)

        assert len(self.problems(monkeypatch, (Widget, refusing), (TimestampedNote, ProtectTruncate(name="t")))) == 1

    def test_refusing_only_an_update_asks_nothing(self, monkeypatch):
        assert self.problems(monkeypatch, (Widget, pgtrigger.Protect(name="frozen", operation=pgtrigger.Update))) == []

    def test_a_trigger_that_watches_a_delete_without_refusing_it_asks_nothing(self, monkeypatch):
        watching = pgtrigger.Trigger(
            name="cascade", when=pgtrigger.After, operation=pgtrigger.Delete, func="RETURN NULL;"
        )

        assert self.problems(monkeypatch, (Widget, watching)) == []

    def test_only_the_apps_given(self, monkeypatch):
        refusing = pgtrigger.Protect(name="no_delete", operation=pgtrigger.Delete)
        monkeypatch.setattr(db_triggers.pgtrigger, "registered", lambda: [(Widget, refusing)])

        assert db_triggers.truncate_protection_problems([types.SimpleNamespace(label="elsewhere")]) == []

    def test_a_swapped_out_model_has_no_table_to_protect(self, monkeypatch, settings):
        from isik.django.apps.notifications.audience.models import Subscription

        settings.ISIK_NOTIFICATIONS_SUBSCRIPTION_MODEL = "testapp.Parcel"
        refusing = pgtrigger.Protect(name="no_delete", operation=pgtrigger.Delete)
        monkeypatch.setattr(db_triggers.pgtrigger, "registered", lambda: [(Subscription, refusing)])

        assert db_triggers.truncate_protection_problems([apps.get_app_config("isik_notifications_audience")]) == []

    def test_the_test_project_has_none(self):
        assert checks.every_table_refusing_a_delete_refuses_a_truncate(app_configs=None) == []

    def test_the_check_reports_them(self, monkeypatch):
        seen = []
        monkeypatch.setattr(
            db_triggers, "truncate_protection_problems", lambda configs: seen.append(configs) or ["one"]
        )

        errors = checks.every_table_refusing_a_delete_refuses_a_truncate(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            ("isik.E015", "one", "See ProtectTruncate (isik.django.apps.common.db).")
        ]
        assert [config.label for config in seen[0]] == ["testapp"]

    def test_isiks_own_kind_policy_refuses_both(self):
        from isik.django.apps.notifications.models import NoticeKindPolicy

        assert {"protect_policy_delete", "protect_policy_truncate"} <= {
            trigger.name for trigger in NoticeKindPolicy._meta.triggers
        }


def test_the_label_check_reads_nothing_without_notifications(monkeypatch):
    monkeypatch.setattr(apps, "is_installed", lambda name: False)

    assert checks.every_declaration_says_what_it_is(app_configs=None) == []


class TestIdentifiers:
    @staticmethod
    def model(table="t", columns=(), constraints=(), indexes=(), *, managed=True, proxy=False):
        meta = types.SimpleNamespace(
            label="testapp.Long",
            db_table=table,
            managed=managed,
            proxy=proxy,
            local_fields=[types.SimpleNamespace(column=column) for column in columns],
            constraints=[types.SimpleNamespace(name=name) for name in constraints],
            indexes=[types.SimpleNamespace(name=name) for name in indexes],
        )
        return types.SimpleNamespace(_meta=meta)

    @staticmethod
    def problems(*models):
        return constraints.identifier_problems([types.SimpleNamespace(get_models=lambda: list(models))])

    def test_each_name_too_long_is_named(self):
        long = "n" * 64

        assert self.problems(self.model(long, [long], [long], [long])) == [
            f"testapp.Long's {what} {long} is 64 characters long, and Postgres keeps 63 - shorten it."
            for what in ("table", "column", "constraint", "index")
        ]

    def test_a_name_exactly_at_the_limit_is_kept_whole(self):
        fits = "n" * 63

        assert self.problems(self.model(fits, [fits], [fits], [fits])) == []

    def test_a_table_migrate_never_makes_asks_nothing(self):
        long = "n" * 64

        assert self.problems(self.model(long, managed=False), self.model(long, proxy=True)) == []

    def test_the_test_project_and_isik_have_none(self):
        assert constraints.identifier_problems(apps.get_app_configs()) == []
        assert checks.every_name_fits_postgres(app_configs=None) == []

    def test_the_check_reports_them(self, monkeypatch):
        seen = []
        monkeypatch.setattr(constraints, "identifier_problems", lambda configs: seen.append(configs) or ["one"])

        errors = checks.every_name_fits_postgres(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            ("isik.E018", "one", "See fitted_name() (isik.django.apps.common.db).")
        ]
        assert [config.label for config in seen[0]] == ["testapp"]


class TestDeclaredNames:
    @staticmethod
    def problems(*models, **options):
        return names.declared_name_problems([types.SimpleNamespace(get_models=lambda: list(models))], **options)

    @staticmethod
    def build(name, meta, bases=None, **fields):
        from django.db import models
        from django.test.utils import isolate_apps

        with isolate_apps("tests.testapp"):
            return type(
                name,
                bases or (models.Model,),
                {
                    "__module__": "tests.testapp.models",
                    "Meta": type("Meta", (), {"app_label": "testapp", **meta}),
                    **fields,
                },
            )

    NAMED = {"db_table": "named", "verbose_name": "named", "verbose_name_plural": "named"}

    def test_a_table_django_named(self):
        model = self.build("Plain", {})

        assert self.problems(model, names={Name.TABLE}) == [
            "testapp.Plain's table is named by Django, testapp_plain - declare its Meta.db_table."
        ]

    def test_a_model_declaring_every_name(self):
        from django.db import models

        target = self.build("Target", self.NAMED)
        model = self.build(
            "Named",
            {**self.NAMED, "indexes": [models.Index(fields=["size"], name="named_size")]},
            size=models.IntegerField(verbose_name="size"),
            target=models.ForeignKey(
                target,
                on_delete=models.CASCADE,
                related_name="named",
                related_query_name="named",
                verbose_name="target",
            ),
            hidden=models.ForeignKey(target, on_delete=models.CASCADE, related_name="+", verbose_name="hidden"),
        )

        assert self.problems(model) == []

    def test_an_index_django_named(self):
        from django.db import models

        model = self.build(
            "Sized", {"db_table": "sized", "indexes": [models.Index(fields=["size"])]}, size=models.IntegerField()
        )

        assert self.problems(model, names={Name.INDEX}) == [
            f"testapp.Sized's index {model._meta.indexes[0].name} is named by Django - give it a name."
        ]

    def test_a_table_migrate_never_makes_asks_for_no_table(self):
        unmanaged = self.build("Elsewhere", {"managed": False})
        proxy = types.SimpleNamespace(_meta=types.SimpleNamespace(managed=True, proxy=True))

        assert self.problems(unmanaged, proxy, self.build("Plain", {}), names={Name.TABLE}) == [
            "testapp.Plain's table is named by Django, testapp_plain - declare its Meta.db_table."
        ]

    def test_relations_naming_nothing(self):
        from django.db import models

        target = self.build("Target", self.NAMED)
        model = self.build(
            "Pointing",
            self.NAMED,
            target=models.ForeignKey(target, on_delete=models.CASCADE, verbose_name="target"),
            one=models.OneToOneField(target, on_delete=models.CASCADE, related_name="one", verbose_name="one"),
        )

        assert self.problems(model, names={Name.RELATED_NAME, Name.RELATED_QUERY_NAME}) == [
            "testapp.Pointing.target's related_name is Django's, pointing_set - declare it, \"+\" for no reverse "
            "accessor.",
            "testapp.Pointing.target's related_query_name is Django's, pointing - declare it.",
            "testapp.Pointing.one's related_query_name is Django's, one - declare it.",
        ]

    def test_a_relation_with_no_reverse_accessor_names_no_query_name(self):
        from django.db import models

        target = self.build("Target", self.NAMED)
        model = self.build(
            "Hiding", self.NAMED, target=models.ForeignKey(target, on_delete=models.CASCADE, related_name="+")
        )

        assert self.problems(model, names={Name.RELATED_NAME, Name.RELATED_QUERY_NAME}) == []

    def test_default_related_name_names_each_relation(self):
        from django.db import models

        target = self.build("Target", self.NAMED)
        model = self.build(
            "Defaulting",
            {**self.NAMED, "default_related_name": "defaultings"},
            target=models.ForeignKey(target, on_delete=models.CASCADE),
        )

        assert self.problems(model, names={Name.RELATED_NAME}) == []
        assert self.problems(model, names={Name.RELATED_QUERY_NAME}) == [
            "testapp.Defaulting.target's related_query_name is Django's, defaultings - declare it."
        ]

    def test_a_many_to_many_through_a_model_django_makes(self):
        from django.db import models

        target = self.build("Target", self.NAMED)
        model = self.build(
            "Tagged",
            self.NAMED,
            tags=models.ManyToManyField(target, related_name="tagged", related_query_name="tagged"),
            named=models.ManyToManyField(target, related_name="+", db_table="tagged_named", verbose_name="named"),
        )

        assert self.problems(model, names={Name.THROUGH_TABLE, Name.THROUGH_MODEL}) == [
            "testapp.Tagged.tags's join table is named by Django, named_tags - declare its db_table.",
            "testapp.Tagged.tags goes through Tagged_tags, a model Django makes - declare its through model.",
            "testapp.Tagged.named goes through Tagged_named, a model Django makes - declare its through model.",
        ]

    def test_a_join_table_alone(self):
        from django.db import models

        target = self.build("Target", self.NAMED)
        model = self.build("Listed", self.NAMED, items=models.ManyToManyField(target, related_name="+"))

        assert self.problems(model, names={Name.THROUGH_TABLE}) == [
            "testapp.Listed.items's join table is named by Django, named_items - declare its db_table."
        ]
        assert len(self.problems(model, names={Name.THROUGH_MODEL})) == 1

    def test_a_many_to_many_through_a_declared_model(self):
        from django.db import models
        from django.test.utils import isolate_apps

        with isolate_apps("tests.testapp"):

            class Target(models.Model):
                class Meta:
                    app_label = "testapp"

            class Joined(models.Model):
                targets = models.ManyToManyField(Target, through="Join", related_name="+")

                class Meta:
                    app_label = "testapp"

            class Join(models.Model):
                joined = models.ForeignKey(Joined, on_delete=models.CASCADE)
                target = models.ForeignKey(Target, on_delete=models.CASCADE)

                class Meta:
                    app_label = "testapp"

            assert self.problems(Joined, names={Name.THROUGH_TABLE, Name.THROUGH_MODEL}) == []

    def test_verbose_names_django_made(self):
        from django.db import models

        model = self.build("OrderLine", {"db_table": "order_line"}, unit_price=models.IntegerField())

        assert self.problems(model, names={Name.VERBOSE_NAME}) == [
            "testapp.OrderLine's verbose_name is Django's, 'order line' - declare its Meta.verbose_name.",
            "testapp.OrderLine's verbose_name_plural is Django's, 'order lines' - declare its "
            "Meta.verbose_name_plural.",
            "testapp.OrderLine.unit_price's verbose_name is Django's, 'unit price' - declare it.",
        ]

    def test_a_verbose_name_given_first(self):
        from django.db import models

        model = self.build("Priced", self.NAMED, price=models.IntegerField("price"))

        assert self.problems(model, names={Name.VERBOSE_NAME}) == []

    def test_only_the_names_asked(self):
        from django.db import models

        model = self.build("Plain", {}, size=models.IntegerField())

        assert self.problems(model, names=set()) == []
        assert len(self.problems(model)) == 4

    def test_models_written_elsewhere_are_held_to_tables_and_indexes_alone(self):
        from django.db import models

        generated = self.build("Generated", {"db_table": "generated"}, size=models.IntegerField())
        generated.isik_generated = object()

        assert self.problems(generated) == []

    def test_a_field_django_adds_asks_nothing(self):
        model = self.build("Bare", self.NAMED)

        assert self.problems(model) == []

    def test_a_field_inherited_from_a_library(self):
        from django.contrib.auth.models import AbstractBaseUser

        model = self.build("Account", self.NAMED, bases=(AbstractBaseUser,))
        verbose = {Name.VERBOSE_NAME}

        assert self.problems(model, names=verbose) == []
        # Django names its own; one it left to generate is read as missing.
        model._meta.get_field("password")._verbose_name = None
        try:
            assert self.problems(model, names=verbose, inherited_from_libraries=False) == []
            assert self.problems(model, names=verbose) == [
                "testapp.Account.password's verbose_name is Django's, 'password' - declare it."
            ]
        finally:
            model._meta.get_field("password")._verbose_name = "password"

    def test_off_unless_asked(self, settings, monkeypatch):
        monkeypatch.setattr(names, "declared_name_problems", lambda configs, **options: ["one"])

        assert checks.every_name_is_declared(app_configs=None) == []
        seen = []
        monkeypatch.setattr(
            names, "declared_name_problems", lambda configs, **options: seen.append((configs, options)) or ["one"]
        )
        isik_areas(settings).CHECKS = {Check.DECLARED_NAMES: {CheckOption.ENABLED: True}}
        errors = checks.every_name_is_declared(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            (
                "isik.E019",
                "one",
                "Declare each name - CheckOption.NAMES says which are held. See isik.django.apps.common.db.names.",
            )
        ]
        configs, options = seen[0]
        assert [config.label for config in configs] == ["testapp"]
        assert options == {"names": frozenset(Name), "inherited_from_libraries": True}
        assert checks.check_options(Check.IDENTIFIERS)[CheckOption.ENABLED] is True

    def test_its_options_reach_it(self, settings, monkeypatch):
        seen = []
        monkeypatch.setattr(names, "declared_name_problems", lambda configs, **options: seen.append(options) or [])
        isik_areas(settings).CHECKS = {
            Check.DECLARED_NAMES: {
                CheckOption.ENABLED: True,
                CheckOption.NAMES: {Name.TABLE},
                CheckOption.INHERITED_FROM_LIBRARIES: False,
            }
        }

        checks.every_name_is_declared(app_configs=None)

        assert seen == [{"names": {Name.TABLE}, "inherited_from_libraries": False}]

    def test_isiks_own_models_declare_every_name(self):
        isiks = [config for config in apps.get_app_configs() if config.name.startswith("isik.")]

        assert len(isiks) > 4
        assert names.declared_name_problems(isiks) == []


class TestTheNamesOption:
    def errors(self, settings, value):
        isik_areas(settings).CHECKS = {Check.DECLARED_NAMES: {CheckOption.NAMES: value}}
        return [error.msg for error in checks.isik_checks_are_configured(None)]

    @pytest.mark.parametrize("value", [{Name.TABLE}, frozenset(Name), [Name.INDEX], (), set()])
    def test_a_collection_of_names(self, settings, value):
        assert self.errors(settings, value) == []

    @pytest.mark.parametrize("value", [Name.TABLE, "table", None])
    def test_one_that_isnt_a_collection(self, settings, value):
        if value is None:
            assert self.errors(settings, value) == []
            return
        assert self.errors(settings, value) == [
            f"ISIK['DJANGO']['CHECKS'][Check.DECLARED_NAMES]'s CheckOption.NAMES is {value!r} - a set of Name members."
        ]

    def test_a_string_where_a_name_belongs(self, settings):
        assert self.errors(settings, {Name.TABLE, "related_name"}) == [
            "ISIK['DJANGO']['CHECKS'][Check.DECLARED_NAMES]'s CheckOption.NAMES names 'related_name' as a string - "
            "write Name.RELATED_NAME."
        ]

    def test_something_else(self, settings):
        assert self.errors(settings, [3]) == [
            "ISIK['DJANGO']['CHECKS'][Check.DECLARED_NAMES]'s CheckOption.NAMES names 3, which isn't a Name: "
            + ", ".join(f"Name.{name.name}" for name in Name)
            + "."
        ]

    def test_another_check_doesnt_take_it(self, settings):
        isik_areas(settings).CHECKS = {Check.LABELS: {CheckOption.NAMES: {Name.TABLE}}}

        assert [error.msg for error in checks.isik_checks_are_configured(None)] == [
            "ISIK['DJANGO']['CHECKS'][Check.LABELS] has CheckOption.NAMES - it takes CheckOption.ENABLED, "
            "CheckOption.SEVERITY."
        ]


class TestMetaInheritance:
    @staticmethod
    def problems(*models):
        return db_models.meta_inheritance_problems([types.SimpleNamespace(get_models=lambda: list(models))])

    @staticmethod
    def build(meta_bases, base=None):
        from django.db import models
        from django.test.utils import isolate_apps

        with isolate_apps("tests.testapp"):
            if base is None:

                class Ordered(models.Model):
                    made = models.IntegerField()

                    class Meta:
                        abstract = True
                        ordering = ["-made"]
                        get_latest_by = "made"
                        verbose_name = "ordered thing"

                base = Ordered
            meta = type("Meta", meta_bases(base), {"app_label": "testapp"})
            return type("Thing", (base,), {"__module__": "tests.testapp.models", "Meta": meta})

    def test_a_meta_dropping_its_bases(self):
        assert self.problems(self.build(lambda base: ())) == [
            "testapp.Thing's Meta drops get_latest_by, ordering, which Ordered.Meta declares - write class "
            "Meta(Ordered.Meta)."
        ]

    def test_a_meta_inheriting_its_bases(self):
        assert self.problems(self.build(lambda base: (base.Meta,))) == []

    def test_an_option_declared_again_is_the_models_own(self):
        from django.db import models
        from django.test.utils import isolate_apps

        with isolate_apps("tests.testapp"):

            class Ordered(models.Model):
                made = models.IntegerField()

                class Meta:
                    abstract = True
                    ordering = ["-made"]

            class Thing(Ordered):
                class Meta:
                    app_label = "testapp"
                    ordering = ["made"]

        assert self.problems(Thing) == []

    def test_a_base_declaring_only_its_own_naming_asks_nothing(self):
        from django.db import models
        from django.test.utils import isolate_apps

        with isolate_apps("tests.testapp"):

            class Named(models.Model):
                class Meta:
                    abstract = True
                    verbose_name = "named"

            class Thing(Named):
                class Meta:
                    app_label = "testapp"

        assert self.problems(Thing) == []

    def test_a_concrete_parent_isnt_a_base_to_inherit(self):
        assert self.problems(Widget) == []

    def test_a_mixin_before_the_base_hides_nothing(self):
        from django.db import models
        from django.test.utils import isolate_apps

        class Mixin:
            pass

        with isolate_apps("tests.testapp"):

            class Ordered(models.Model):
                class Meta:
                    abstract = True
                    ordering = ["id"]

            class Thing(Mixin, Ordered):
                class Meta:
                    app_label = "testapp"

        assert self.problems(Thing) == [
            "testapp.Thing's Meta drops ordering, which Ordered.Meta declares - write class Meta(Ordered.Meta)."
        ]

    def test_the_test_project_and_isik_have_none(self):
        assert db_models.meta_inheritance_problems(apps.get_app_configs()) == []
        assert checks.every_meta_inherits_its_bases(app_configs=None) == []

    def test_the_check_reports_them(self, monkeypatch):
        seen = []
        monkeypatch.setattr(db_models, "meta_inheritance_problems", lambda configs: seen.append(configs) or ["one"])

        errors = checks.every_meta_inherits_its_bases(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            ("isik.E020", "one", "See meta_inheritance_problems() (isik.django.apps.common.db.models).")
        ]
        assert [config.label for config in seen[0]] == ["testapp"]


class TestConstraintMessages:
    REASON = "It guards a column no request ever writes, only the nightly import does."

    @staticmethod
    def problems(*models):
        return constraints.violation_message_problems([types.SimpleNamespace(get_models=lambda: list(models))])

    @staticmethod
    def build(*declared, proxy_too=False):
        import uuid

        from django.db import models
        from django.test.utils import isolate_apps

        name = f"Constrained{uuid.uuid4().hex[:8]}"
        with isolate_apps("tests.testapp"):
            model = type(
                name,
                (models.Model,),
                {
                    "__module__": "tests.testapp.models",
                    "Meta": type("Meta", (), {"app_label": "testapp", "constraints": list(declared)}),
                    "size": models.IntegerField(),
                    "label": models.CharField(max_length=8),
                },
            )
            proxy = type(
                f"{name}Proxy",
                (model,),
                {
                    "__module__": "tests.testapp.models",
                    "Meta": type("Meta", (), {"proxy": True, "app_label": "testapp"}),
                },
            )
        return (model, proxy) if proxy_too else model

    def refused(self, model, constraint_name):
        return [
            f"{model._meta.label}'s constraint {constraint_name} says only that it is violated - give it a "
            "violation_error_message, or NoViolationMessage(reason=...) why not."
        ]

    def test_a_constraint_with_djangos_default_is_named(self):
        from django.db import models

        model = self.build(models.CheckConstraint(condition=models.Q(size__gt=0), name="positive"))

        assert self.problems(model) == self.refused(model, "positive")

    def test_a_constraint_saying_why_asks_nothing(self):
        from django.db import models

        model = self.build(
            models.CheckConstraint(condition=models.Q(size__gt=0), name="positive", violation_error_message="Grows.")
        )

        assert self.problems(model) == []

    def test_a_blank_message_says_nothing(self):
        from django.db import models

        model = self.build(
            models.CheckConstraint(condition=models.Q(size__gt=0), name="positive", violation_error_message="  ")
        )

        assert self.problems(model) == self.refused(model, "positive")

    def test_an_exemption_answers_it(self):
        from django.db import models

        model = self.build(
            models.CheckConstraint(
                condition=models.Q(size__gt=0),
                name="positive",
                violation_error_message=constraints.NoViolationMessage(reason=self.REASON),
            )
        )

        assert self.problems(model) == []

    @pytest.mark.parametrize("nulls_distinct", [None, False])
    def test_a_unique_over_plain_fields_is_worded_by_django(self, nulls_distinct):
        from django.db import models

        model = self.build(
            models.UniqueConstraint(fields=["size", "label"], name="once", nulls_distinct=nulls_distinct)
        )

        assert self.problems(model) == []

    def test_a_unique_with_a_condition_isnt(self):
        from django.db import models

        model = self.build(models.UniqueConstraint(fields=["label"], condition=models.Q(size__gt=0), name="once"))

        assert self.problems(model) == self.refused(model, "once")

    def test_a_unique_over_an_expression_isnt(self):
        from django.db import models
        from django.db.models.functions import Lower

        model = self.build(models.UniqueConstraint(Lower("label"), name="once"))

        assert self.problems(model) == self.refused(model, "once")

    def test_a_proxy_is_its_concrete_models_to_answer(self):
        from django.db import models

        model, proxy = self.build(
            models.CheckConstraint(condition=models.Q(size__gt=0), name="positive"), proxy_too=True
        )

        assert self.problems(proxy) == []
        assert self.problems(model, proxy) == self.refused(model, "positive")

    def test_the_test_project_and_isik_have_none(self):
        assert constraints.violation_message_problems(apps.get_app_configs()) == []
        assert checks.every_constraint_says_what_it_refuses(app_configs=None) == []

    def test_the_check_reports_them(self, monkeypatch):
        seen = []
        monkeypatch.setattr(constraints, "violation_message_problems", lambda configs: seen.append(configs) or ["one"])

        errors = checks.every_constraint_says_what_it_refuses(app_configs=None)

        assert [(error.id, error.msg, error.hint) for error in errors] == [
            ("isik.E021", "one", "See NoViolationMessage (isik.django.apps.common.db).")
        ]
        assert [config.label for config in seen[0]] == ["testapp"]
