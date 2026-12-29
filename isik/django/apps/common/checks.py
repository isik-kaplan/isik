"""
isik's own system checks - each on by default, and each tuned or turned off in `ISIK['DJANGO']['CHECKS']`, named
by the enums here rather than by strings:

    from isik.django.apps.common.checks import Check, CheckOption, Severity

    ISIK['DJANGO']['CHECKS'] = {
        Check.DOCUMENTATION: {CheckOption.APPS: ["billing", "accounts"]},
        Check.IDEMPOTENCY: {CheckOption.URLCONFS: ["config.urls.api"]},
        Check.NOT_ATOMIC: {CheckOption.SEVERITY: Severity.WARNING},
        Check.HISTORY_INDEXES: {CheckOption.ENABLED: False},
    }

Every check takes `CheckOption.ENABLED` (default True, but False for `Check.DECLARED_NAMES` and
`Check.SCHEDULED_TASK_DESCRIPTIONS` - policies, not faults) and `CheckOption.SEVERITY` (a `Severity`, default the
check's own). A check over routed views takes `CheckOption.URLCONFS` - every urlconf the project serves by default
(`project_urlconfs()`), and a warning, `isik.W003`, names each served one it is told to skip. A check over models
takes `CheckOption.APPS`, app labels - the project's own apps by default (`project_app_configs()`).
`Check.DOCUMENTATION` and `Check.DECLARED_NAMES` also take `CheckOption.INHERITED_FROM_LIBRARIES` - True by default;
False leaves out the fields a model inherits unchanged from a library's abstract base. `Check.DECLARED_NAMES` takes
`CheckOption.NAMES` too, the set of `Name` members it holds a project's models to - every one by default. Anything
else in `ISIK['DJANGO']['CHECKS']` - a string where an enum belongs included - is an error, `isik.E012`.

| check                      | id                     | what it refuses                                              |
|----------------------------|------------------------|--------------------------------------------------------------|
| Check.VALIDATORS           | isik.E001              | a validator that doesn't say whether it holds at the column  |
| Check.CONCURRENCY_TOKENS   | isik.E002              | a precondition view comparing a token a write can keep       |
| Check.PRECONDITION_OPTIONS | isik.E003, isik.W001   | precondition options that are invalid or undo each other    |
| Check.RELATION_LOCKS       | isik.W002              | a covered relation whose lock trigger isn't installed        |
| Check.VERSION_READS        | isik.E004              | a write asking If-Match with no read handing out the version |
| Check.IDEMPOTENCY          | isik.E005              | a routed write that honors no Idempotency-Key                |
| Check.SINGLETONS           | isik.E006              | a flattened singleton no unique constraint proves            |
| Check.PRECONDITIONS        | isik.E007              | a routed write to one object that asks no If-Match           |
| Check.HISTORY_INDEXES      | isik.E008              | an event model without its (pgh_obj, -pgh_id) index          |
| Check.EXEMPTIONS           | isik.E009              | an exemption loading the project didn't see                  |
| Check.DOCUMENTATION        | isik.E010              | a field without help_text or db_comment                      |
| Check.NOT_ATOMIC           | isik.E011              | a view outside ATOMIC_REQUESTS that doesn't say why          |
| Check.KEPT_FIELD_CONDITIONS | isik.E013             | a trigger condition comparing version or updated_at          |
| Check.NOTIFICATIONS        | isik.E014, isik.W004-9 | a notifications declaration that can't work, a retired kind |
| Check.TRUNCATE_PROTECTION  | isik.E015              | a table refusing a row's DELETE and not a TRUNCATE           |
| Check.LABELS               | isik.E016              | a notice kind, feature or setting that can't say what it is  |
| Check.FEATURES             | isik.E017              | a features setting or declaration that can't work            |
| Check.IDENTIFIERS          | isik.E018              | a table, column, constraint or index name Postgres would cut |
| Check.DECLARED_NAMES       | isik.E019 (off)        | each name of CheckOption.NAMES Django generates for a model  |
| Check.META_INHERITANCE     | isik.E020              | a Meta dropping an abstract base's Meta options              |
| Check.CONSTRAINT_MESSAGES  | isik.E021              | a constraint answering a violation with only its name        |
| Check.SCOPED_KEYS          | isik.E025              | a plain key between two models in one scope                  |
| Check.CHOICE_RULES         | isik.E026              | choice rules on a model that can't hold them                 |
| Check.SYNC                 | isik.E027              | a sync setting or syncs() declaration that can't work        |
| Check.INBOUND              | isik.E028              | an inbound setting or source declaration that can't work     |
| Check.ACCOUNTS             | isik.E029              | account deletion that can't work or leaves a person's rows   |
| Check.APPEND_ONLY_HISTORY  | isik.E030              | a history whose events can be edited, not saying why         |
| Check.SCHEDULING           | isik.E031              | a scheduled task that can't run or can't be what it says     |
| Check.RICH_TEXT            | isik.E032              | a rich text field whose format or attachments can't work     |
| Check.SCHEDULED_TASK_DESCRIPTIONS | isik.E033 (off) | a scheduled task without a title or a description            |
| Check.PERMISSIONS          | isik.E034              | declared permissions that can't be a vocabulary              |
| Check.BILLING              | isik.E035              | a billing setting the app can't work with                    |
| Check.EXPORTS              | isik.E036              | an export that can't be written or leaves data out or in     |
| Check.REFERENCES           | isik.E037, isik.W011   | a rich text reference that can't work, or finds nothing     |
| Check.TASKS                | isik.E038              | a task app setting, model or declaration that can't work    |
| Check.HASHED_HISTORY       | isik.E039              | a history keeping digests with no key to key them by        |

These always run: `isik.E022` refuses an `ISIK` that isn't a dict of the keys isik reads, `isik.E023` a
swappable model setting a project set itself that disagrees with the model `ISIK` names for it, and - where
`ISIK['DJANGO']['SMS']` is set - `isik.E024` an SMS sender configured wrong and `isik.W010` one sending nothing
anywhere while DEBUG is off.
"""

import difflib
import functools
import sys
from enum import Enum

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.utils.module_loading import import_string

from isik._internal.translation import gettext as _
from isik.django import conf as isik_conf
from isik.django.conf import django_area


# Plain enums, not StrEnums: a string never equals a member, so a string in ISIK['DJANGO']['CHECKS'] is refused
# rather than quietly taken.
class Check(Enum):
    """Each of isik's system checks - a key of `ISIK['DJANGO']['CHECKS']`."""

    VALIDATORS = "validators"
    CONCURRENCY_TOKENS = "concurrency_tokens"
    PRECONDITION_OPTIONS = "precondition_options"
    RELATION_LOCKS = "relation_locks"
    VERSION_READS = "version_reads"
    IDEMPOTENCY = "idempotency"
    SINGLETONS = "singletons"
    PRECONDITIONS = "preconditions"
    HISTORY_INDEXES = "history_indexes"
    EXEMPTIONS = "exemptions"
    DOCUMENTATION = "documentation"
    NOT_ATOMIC = "not_atomic"
    KEPT_FIELD_CONDITIONS = "kept_field_conditions"
    NOTIFICATIONS = "notifications"
    TRUNCATE_PROTECTION = "truncate_protection"
    LABELS = "labels"
    FEATURES = "features"
    IDENTIFIERS = "identifiers"
    DECLARED_NAMES = "declared_names"
    META_INHERITANCE = "meta_inheritance"
    CONSTRAINT_MESSAGES = "constraint_messages"
    SCOPED_KEYS = "scoped_keys"
    CHOICE_RULES = "choice_rules"
    SYNC = "sync"
    INBOUND = "inbound"
    ACCOUNTS = "accounts"
    APPEND_ONLY_HISTORY = "append_only_history"
    SCHEDULING = "scheduling"
    RICH_TEXT = "rich_text"
    SCHEDULED_TASK_DESCRIPTIONS = "scheduled_task_descriptions"
    PERMISSIONS = "permissions"
    BILLING = "billing"
    EXPORTS = "exports"
    REFERENCES = "references"
    TASKS = "tasks"
    HASHED_HISTORY = "hashed_history"


class CheckOption(Enum):
    """What a check's `ISIK['DJANGO']['CHECKS']` entry sets - the keys of its dict."""

    ENABLED = "enabled"
    SEVERITY = "severity"
    URLCONFS = "urlconfs"
    APPS = "apps"
    INHERITED_FROM_LIBRARIES = "inherited_from_libraries"
    NAMES = "names"


class Name(Enum):
    """A name Django generates for a model that leaves it unset - what `CheckOption.NAMES` holds."""

    TABLE = "table"
    INDEX = "index"
    RELATED_NAME = "related_name"
    RELATED_QUERY_NAME = "related_query_name"
    THROUGH_TABLE = "through_table"
    THROUGH_MODEL = "through_model"
    VERBOSE_NAME = "verbose_name"


class Severity(Enum):
    """What a check's messages are reported as - `CheckOption.SEVERITY`'s value."""

    ERROR = "error"
    WARNING = "warning"


SEVERITIES = {Severity.ERROR: Error, Severity.WARNING: Warning}

# {check: the options it takes beyond ENABLED and SEVERITY}
CHECKS = {
    Check.VALIDATORS: (),
    Check.CONCURRENCY_TOKENS: (CheckOption.URLCONFS,),
    Check.PRECONDITION_OPTIONS: (CheckOption.URLCONFS,),
    Check.RELATION_LOCKS: (),
    Check.VERSION_READS: (CheckOption.URLCONFS,),
    Check.IDEMPOTENCY: (CheckOption.URLCONFS,),
    Check.SINGLETONS: (),
    Check.PRECONDITIONS: (CheckOption.URLCONFS,),
    Check.HISTORY_INDEXES: (CheckOption.APPS,),
    Check.EXEMPTIONS: (CheckOption.URLCONFS,),
    Check.DOCUMENTATION: (CheckOption.APPS, CheckOption.INHERITED_FROM_LIBRARIES),
    Check.NOT_ATOMIC: (CheckOption.URLCONFS,),
    Check.KEPT_FIELD_CONDITIONS: (CheckOption.APPS,),
    Check.NOTIFICATIONS: (),
    Check.TRUNCATE_PROTECTION: (CheckOption.APPS,),
    Check.LABELS: (),
    Check.FEATURES: (),
    Check.IDENTIFIERS: (CheckOption.APPS,),
    Check.DECLARED_NAMES: (CheckOption.APPS, CheckOption.INHERITED_FROM_LIBRARIES, CheckOption.NAMES),
    Check.META_INHERITANCE: (CheckOption.APPS,),
    Check.CONSTRAINT_MESSAGES: (CheckOption.APPS,),
    Check.SCOPED_KEYS: (CheckOption.APPS,),
    Check.CHOICE_RULES: (CheckOption.APPS,),
    Check.SYNC: (),
    Check.INBOUND: (),
    Check.ACCOUNTS: (),
    Check.APPEND_ONLY_HISTORY: (CheckOption.APPS,),
    Check.SCHEDULING: (),
    Check.RICH_TEXT: (),
    Check.SCHEDULED_TASK_DESCRIPTIONS: (),
    Check.PERMISSIONS: (),
}

# Checks a project turns on, rather than off: each refuses what's a choice, not a mistake.
OFF_UNLESS_ASKED = {Check.DECLARED_NAMES, Check.SCHEDULED_TASK_DESCRIPTIONS}

DEFAULTS = {
    CheckOption.ENABLED: True,
    CheckOption.SEVERITY: None,
    CheckOption.URLCONFS: None,
    CheckOption.APPS: None,
    CheckOption.INHERITED_FROM_LIBRARIES: True,
    CheckOption.NAMES: frozenset(Name),
}


def _configured():
    return django_area("CHECKS") or {}


def check_options(check):
    """The options `check` runs with: its `ISIK['DJANGO']['CHECKS']` entry over the defaults."""
    defaults = {**DEFAULTS, CheckOption.ENABLED: check not in OFF_UNLESS_ASKED}
    given = _configured().get(check)
    return {**defaults, **given} if isinstance(given, dict) else defaults


def isik_check(check, *tags):
    """
    Registers `function(options)` as `check`: skipped when `ISIK['DJANGO']['CHECKS']` turns it off, and its messages
    given the severity `ISIK['DJANGO']['CHECKS']` sets, keeping their ids.
    """

    def decorate(function):
        @register(*tags)
        @functools.wraps(function)
        def registered(app_configs, **kwargs):
            return run_check(check, function, **kwargs)

        return registered

    return decorate


def run_check(check, function, **kwargs):
    """Runs `function(options, **kwargs)` as `check` - see `isik_check()`."""
    options = check_options(check)
    if not options[CheckOption.ENABLED]:
        return []
    messages = function(options, **kwargs)
    severity = SEVERITIES.get(options[CheckOption.SEVERITY])
    if severity is None:
        return messages
    return [severity(message.msg, hint=message.hint, obj=message.obj, id=message.id) for message in messages]


def _project_configs(options):
    from isik.django.apps.common.project import project_app_configs

    return project_app_configs(options[CheckOption.APPS])


def _views_installed():
    return apps.is_installed("rest_framework")


def _as_member(value, enum):
    """The member a string names, by its value or its name - to say which to write instead."""
    return next((member for member in enum if value in (member.value, member.name)), None)


def _key_problem(key, enum, where):
    """Why `key` isn't a member of `enum` - a string naming one, or nothing of it at all."""
    member = _as_member(key, enum)
    if member is not None:
        return _("%(where)s names %(key)r as a string - write %(member)s.") % {
            "where": where,
            "key": key,
            "member": f"{enum.__name__}.{member.name}",
        }
    return _("%(where)s names %(key)r, which isn't a %(enum)s: %(members)s.") % {
        "where": where,
        "key": key,
        "enum": enum.__name__,
        "members": ", ".join(f"{enum.__name__}.{member.name}" for member in enum),
    }


def _entry_problems(check, options):
    where = f"ISIK['DJANGO']['CHECKS'][Check.{check.name}]"
    problems = []
    takes = (CheckOption.ENABLED, CheckOption.SEVERITY, *CHECKS[check])
    for option in options:
        if not isinstance(option, CheckOption):
            problems.append(_key_problem(option, CheckOption, where))
        elif option not in takes:
            problems.append(
                _("%(where)s has CheckOption.%(option)s - it takes %(takes)s.")
                % {
                    "where": where,
                    "option": option.name,
                    "takes": ", ".join(f"CheckOption.{each.name}" for each in takes),
                }
            )
    problems.extend(_names_problems(options.get(CheckOption.NAMES), where))
    severity = options.get(CheckOption.SEVERITY)
    if severity is not None and not isinstance(severity, Severity):
        member = _as_member(severity, Severity)
        problems.append(
            _("%(where)s's severity is %(value)r - write %(choices)s.")
            % {
                "where": where,
                "value": severity,
                "choices": f"Severity.{member.name}"
                if member is not None
                else ", ".join(f"Severity.{each.name}" for each in Severity),
            }
        )
    return problems


def _names_problems(names, where):
    if names is None:
        return []
    if not isinstance(names, (set, frozenset, list, tuple)):
        return [
            _("%(where)s's CheckOption.NAMES is %(value)r - a set of Name members.") % {"where": where, "value": names}
        ]
    return [_key_problem(name, Name, f"{where}'s CheckOption.NAMES") for name in names if not isinstance(name, Name)]


def _blind_spots(check, options):
    from isik.django.apps.common.urlconfs import project_urlconfs

    given = options.get(CheckOption.URLCONFS)
    if given is None or not options.get(CheckOption.ENABLED, True):
        return []
    checked = project_urlconfs(given)
    skipped = [urlconf for urlconf in project_urlconfs() if urlconf not in checked]
    if not skipped:
        return []
    return [
        Warning(
            _("ISIK['DJANGO']['CHECKS'][Check.%(name)s] leaves served urlconfs unchecked: %(urlconfs)s.")
            % {"name": check.name, "urlconfs": ", ".join(skipped)},
            hint=_("Leave out CheckOption.URLCONFS to check every urlconf the project serves."),
            id="isik.W003",
        )
    ]


@register()
def isik_checks_are_configured(app_configs, **kwargs):
    """
    `ISIK['DJANGO']['CHECKS']` names only checks, options and severities there are, each by its enum - and says when
    it leaves served urlconfs unchecked.
    """
    configured = _configured()
    if not isinstance(configured, dict):
        return [Error(_("ISIK['DJANGO']['CHECKS'] is %(value)r, not a dict.") % {"value": configured}, id="isik.E012")]
    hint = _("See isik.django.apps.common.checks.")
    problems = []
    warnings = []
    for check, options in configured.items():
        if not isinstance(check, Check):
            problems.append(_key_problem(check, Check, "ISIK['DJANGO']['CHECKS']"))
        elif not isinstance(options, dict):
            problems.append(
                _("ISIK['DJANGO']['CHECKS'][Check.%(name)s] is %(value)r, not a dict.")
                % {"name": check.name, "value": options}
            )
        else:
            problems.extend(_entry_problems(check, options))
            warnings.extend(_blind_spots(check, options))
    return [Error(problem, hint=hint, id="isik.E012") for problem in problems] + warnings


def _unknown_keys(given, known, where):
    problems = []
    for key in given:
        if key in known:
            continue
        close = difflib.get_close_matches(str(key), known)
        problems.append(
            _("%(where)s names %(key)r - did you mean %(match)r?") % {"where": where, "key": key, "match": close[0]}
            if close
            else _("%(where)s names %(key)r, which isn't one of %(known)s.")
            % {"where": where, "key": key, "known": ", ".join(known)}
        )
    return problems


def _isik_problems():
    if not hasattr(settings, isik_conf.SETTING):
        return []
    given = getattr(settings, isik_conf.SETTING)
    if not isinstance(given, dict):
        return [_("ISIK is %(value)r, not a dict.") % {"value": given}]
    problems = _unknown_keys(given, list(isik_conf.KEYS), "ISIK")
    django = given.get("DJANGO", {})
    if not isinstance(django, dict):
        return [*problems, _("ISIK['DJANGO'] is %(value)r, not a dict.") % {"value": django}]
    problems += _unknown_keys(django, list(isik_conf.DJANGO_AREAS), "ISIK['DJANGO']")
    for area, keys in isik_conf.AREA_KEYS.items():
        values = django.get(area, {})
        where = f"ISIK['DJANGO']['{area}']"
        if isinstance(values, dict):
            problems += _unknown_keys(values, list(keys), where)
        else:
            problems.append(_("%(where)s is %(value)r, not a dict.") % {"where": where, "value": values})
    return problems


def _swappable_problems():
    problems = []
    for name, (area, key) in isik_conf.SWAPPABLE_SETTINGS.items():
        named = (django_area(area) or {}).get(key)
        if named is not None and getattr(settings, name) != named:
            problems.append(
                _(
                    "%(setting)s is %(set)r, and ISIK['DJANGO']['%(area)s']['%(key)s'] is %(named)r - name the "
                    "model in ISIK alone."
                )
                % {"setting": name, "set": getattr(settings, name), "area": area, "key": key, "named": named}
            )
    return problems


@register()
def isik_is_configured(app_configs, **kwargs):
    """
    `ISIK` holds only the keys isik reads - `isik.E022` - and every swappable model setting is the model `ISIK`
    names for it - `isik.E023`.
    """
    hint = _("See isik.django.conf.")
    return [Error(problem, hint=hint, id="isik.E022") for problem in _isik_problems()] + [
        Error(problem, hint=hint, id="isik.E023") for problem in _swappable_problems()
    ]


@register()
def sms_senders_are_configured(app_configs, **kwargs):
    """
    Each SMS sender is configured as its backend takes - `isik.E024` - and sends somewhere with DEBUG off -
    `isik.W010`.
    """
    if django_area("SMS") is None:
        return []
    from isik.django.sms.checks import sender_problems

    errors, warnings = sender_problems()
    hint = _("See isik.django.sms.")
    return [Error(problem, hint=hint, id="isik.E024") for problem in errors] + [
        Warning(problem, hint=_("Name a sender that sends, or silence isik.W010 where that's meant."), id="isik.W010")
        for problem in warnings
    ]


@isik_check(Check.VALIDATORS)
def every_validator_says_whether_it_can_hold_at_the_column(options, **kwargs):
    """A rule kept only in `full_clean()` is one a direct write ignores - see `db/constraints.py`.

    The validator nobody thought about is the one that errors, rather than the one that quietly
    stays in Python.
    """
    from isik.common.utils.exemptions import enforced
    from isik.django.apps.common.db.constraints import NoDatabaseForm, unclassified_validators

    if not enforced(NoDatabaseForm):  # its rule set to Requirement.OFF asks the same as turning this check off
        return []
    unanswered = unclassified_validators()
    if not unanswered:
        return []

    return [
        Error(
            _("Validators do not say whether they can hold at the column: %(names)s")
            % {"names": ", ".join(unanswered)},
            hint=_(
                "Give the class an `as_condition`, decorate it with `no_database_form(reason)`, or "
                "wrap the instance in `python_only_validator(validator, reason=...)`."
            ),
            id="isik.E001",
        )
    ]


@isik_check(Check.CONCURRENCY_TOKENS)
def every_precondition_view_compares_a_token_it_can_trust(options, **kwargs):
    """A concurrency token that a write can leave unchanged lets a stale write through - see `PreconditionMixin`."""
    if not _views_installed():
        return []
    from isik.django.drf.viewsets.preconditions import precondition_problems

    return [
        Error(
            problem,
            hint=_(
                "See PreconditionMixin (isik.django.drf.viewsets.preconditions) and concurrency tokens "
                "(isik.django.apps.common.db.concurrency)."
            ),
            id="isik.E002",
        )
        for problem in precondition_problems(options[CheckOption.URLCONFS])
    ]


@isik_check(Check.PRECONDITION_OPTIONS)
def every_precondition_view_has_options_that_make_sense(options, **kwargs):
    """An option holding a value it can't take, or two that undo each other - see `PreconditionMixin`."""
    if not _views_installed():
        return []
    from isik.django.drf.viewsets.preconditions import precondition_option_problems, precondition_option_warnings

    hint = _("See PreconditionMixin's options (isik.django.drf.viewsets.preconditions).")
    urlconfs = options[CheckOption.URLCONFS]
    return [Error(problem, hint=hint, id="isik.E003") for problem in precondition_option_problems(urlconfs)] + [
        Warning(warning, hint=hint, id="isik.W001") for warning in precondition_option_warnings(urlconfs)
    ]


def apps_migrating(database):
    """The labels of the apps with migrations not yet applied on `database`."""
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connections[database])
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return {migration.app_label for migration, _backwards in plan}


@isik_check(Check.RELATION_LOCKS, Tags.database)
def every_concurrency_relation_is_locked(options, databases=None, **kwargs):
    """
    A relation a version covers is safe only while its trigger locks the owner row - see
    `concurrency_relations`. A warning, not an error: `migrate` runs this before it applies the
    migration that installs the trigger, and an error would stop it doing so. A relation whose owner's app
    has migrations still to apply on the database is left alone - applying them is what installs it, so
    `migrate` doesn't warn of the triggers it's about to install.
    """
    from isik.django.apps.common.db.models import relation_locks

    warnings = []
    for database in databases or ():
        migrating = apps_migrating(database)
        for owner, relation, proxy, trigger in relation_locks:
            if owner._meta.app_label in migrating:
                continue
            status, _enabled = trigger.get_installation_status(proxy, database=database)
            # A database the router keeps the model off holds no such table to lock.
            if status in ("INSTALLED", "UNALLOWED"):
                continue
            warnings.append(
                Warning(
                    _(
                        "%(owner)s's version covers %(relation)r, but the trigger locking it on %(table)s is "
                        "%(status)s on database %(database)r - a change to it can slip past a write's If-Match."
                    )
                    % {
                        "owner": owner._meta.label,
                        "relation": relation,
                        "table": proxy._meta.db_table,
                        "status": status.lower(),
                        "database": database,
                    },
                    hint=_("Run makemigrations and migrate - the trigger is in the migrations of %(app)s.")
                    % {"app": owner._meta.app_label},
                    id="isik.W002",
                )
            )
    return warnings


@isik_check(Check.VERSION_READS)
def every_guarded_write_has_a_version_to_read(options, **kwargs):
    """A write that asks If-Match, with no read handing out the version, leaves a client nothing to name."""
    if not _views_installed():
        return []
    from isik.django.drf.viewsets.preconditions import precondition_read_problems

    hint = _("See PreconditionMixin's version reads (isik.django.drf.viewsets.preconditions).")
    problems = precondition_read_problems(options[CheckOption.URLCONFS])
    return [Error(problem, hint=hint, id="isik.E004") for problem in problems]


def _named(routed):
    view = routed.view.__qualname__
    return f"{view}.{routed.action}" if routed.action else view


def _uncovered(report):
    """Each uncovered (view, method) once - a router routes one action under several patterns."""
    return list(dict.fromkeys((_named(entry.routed), entry.routed.method) for entry in report if entry.is_uncovered))


@isik_check(Check.IDEMPOTENCY)
def every_routed_write_honors_an_idempotency_key(options, **kwargs):
    """A write a client can't safely retry is one a dropped response makes it do twice - see `IdempotencyMixin`."""
    if not _views_installed():
        return []
    from isik.django.apps.idempotency.coverage import idempotency_coverage

    return [
        Error(
            _("%(view)s answers %(method)s without honoring an Idempotency-Key.") % {"view": view, "method": method},
            hint=_(
                "Add IdempotencyMixin (BaseModelViewSet has it) with the method in idempotent_methods, or exempt "
                "the action in idempotency_exempt_actions."
            ),
            id="isik.E005",
        )
        for view, method in _uncovered(idempotency_coverage(options[CheckOption.URLCONFS]))
    ]


@isik_check(Check.SINGLETONS)
def every_flattened_singleton_is_proven(options, **kwargs):
    """A singleton nothing proves is one a second row makes ambiguous - see `FlattenedSingletonRelatedMixin`."""
    if not _views_installed():
        return []
    from isik.django.drf.serializers.flattened_singleton_related import singleton_related_problems

    hint = _("See FlattenedSingletonRelatedMixin (isik.django.drf.serializers).")
    return [Error(problem, hint=hint, id="isik.E006") for problem in singleton_related_problems()]


@isik_check(Check.PRECONDITIONS)
def every_routed_write_to_one_object_asks_if_match(options, **kwargs):
    """A write to one object without If-Match overwrites what its client never saw - see `PreconditionMixin`."""
    if not _views_installed():
        return []
    from isik.django.drf.coverage import precondition_coverage

    return [
        Error(
            _("%(view)s answers %(method)s without asking If-Match.") % {"view": view, "method": method},
            hint=_(
                "Add PreconditionMixin (BaseModelViewSet has it) with the method in precondition_methods, or "
                "exempt the action in precondition_exempt_actions."
            ),
            id="isik.E007",
        )
        for view, method in _uncovered(precondition_coverage(options[CheckOption.URLCONFS]))
    ]


@isik_check(Check.HISTORY_INDEXES)
def every_event_model_indexes_its_streams(options, **kwargs):
    """A history read one object at a time, without the index for it, slows with the square of its length."""
    if not apps.is_installed("pghistory"):
        return []
    from isik.django.apps.common.db.history import history_index_problems

    hint = _("See object_stream_index(table) (isik.django.apps.common.db.history).")
    return [Error(problem, hint=hint, id="isik.E008") for problem in history_index_problems(_project_configs(options))]


@isik_check(Check.APPEND_ONLY_HISTORY, Tags.models)
def every_history_is_append_only(options, **kwargs):
    """A history records what happened only while nothing can rewrite it."""
    from isik.django.apps.common.db.history import history_append_only_problems

    hint = _("See track_history() and EditableHistory (isik.django.apps.common.db).")
    return [
        Error(problem, hint=hint, id="isik.E030") for problem in history_append_only_problems(_project_configs(options))
    ]


@isik_check(Check.HASHED_HISTORY, Tags.models)
def every_hashed_history_has_a_key(options, **kwargs):
    """A hashed column's digest is keyed, and a write its history can't key is refused."""
    from isik.django.apps.common.db.history import hashed_history_problems

    hint = _("See track_history(hashed=...) (isik.django.apps.common.db).")
    return [Error(problem, hint=hint, id="isik.E039") for problem in hashed_history_problems(_project_configs(options))]


@isik_check(Check.TRUNCATE_PROTECTION, Tags.models)
def every_table_refusing_a_delete_refuses_a_truncate(options, **kwargs):
    """A row that can't be deleted one at a time mustn't go a tableful at a time either."""
    from isik.django.apps.common.db.triggers import truncate_protection_problems

    hint = _("See ProtectTruncate (isik.django.apps.common.db).")
    return [
        Error(problem, hint=hint, id="isik.E015") for problem in truncate_protection_problems(_project_configs(options))
    ]


@isik_check(Check.IDENTIFIERS, Tags.models)
def every_name_fits_postgres(options, **kwargs):
    """Postgres cuts a name past 63 characters without a word, so what it holds isn't what was declared."""
    from isik.django.apps.common.db.constraints import identifier_problems

    hint = _("See fitted_name() (isik.django.apps.common.db).")
    return [Error(problem, hint=hint, id="isik.E018") for problem in identifier_problems(_project_configs(options))]


@isik_check(Check.DECLARED_NAMES, Tags.models)
def every_name_is_declared(options, **kwargs):
    """A project declaring its own names holds every model to it - the next one added included."""
    from isik.django.apps.common.db.names import declared_name_problems

    hint = _("Declare each name - CheckOption.NAMES says which are held. See isik.django.apps.common.db.names.")
    problems = declared_name_problems(
        _project_configs(options),
        names=options[CheckOption.NAMES],
        inherited_from_libraries=options[CheckOption.INHERITED_FROM_LIBRARIES],
    )
    return [Error(problem, hint=hint, id="isik.E019") for problem in problems]


@isik_check(Check.SCOPED_KEYS, Tags.models)
def every_key_in_a_scope_stays_in_it(options, **kwargs):
    """A key between two models scoped by one field is a ScopedForeignKey - the next one added included."""
    from isik.django.apps.common.db.scopes import scoped_key_problems

    hint = _("See isik.django.apps.common.db.scopes.")
    return [Error(problem, hint=hint, id="isik.E025") for problem in scoped_key_problems(_project_configs(options))]


@isik_check(Check.CHOICE_RULES, Tags.models)
def every_choice_rule_is_held(options, **kwargs):
    """A field's retired values and transitions hold on a managed FullCleanOnSaveModel, and nowhere else."""
    from isik.django.apps.common.db.choices import choice_rule_problems

    hint = _("Base the model on FullCleanOnSaveModel, or see isik.django.apps.common.db.choices.")
    return [Error(problem, hint=hint, id="isik.E026") for problem in choice_rule_problems(_project_configs(options))]


def rich_text_problems():
    """
    Each `RichTextField` that can't work, one sentence each: one whose format isn't a `Format` - or names none that
    imports - and one showing attachments while the attachments app isn't installed.
    """
    fields = sys.modules.get("isik.django.apps.common.db.richtext.fields")
    if fields is None:
        # Nothing imported it, so no model has one.
        return []
    problems = []
    for model in apps.get_models():
        for field in model._meta.fields:
            if isinstance(field, fields.RichTextField):
                problems.extend(_rich_text_field_problems(f"{model._meta.label}.{field.name}", field))
    return problems


def _rich_text_field_problems(where, field):
    from isik.django.apps.common.db.richtext.formats import Format

    try:
        format = field.format
    except ImportError as error:
        return [_("%(field)s's format doesn't import: %(error)s") % {"field": where, "error": error}]
    problems = []
    if not isinstance(format, Format):
        problems.append(_("%(field)s's format is %(format)r, not a Format.") % {"field": where, "format": format})
    if field.attachments and not apps.is_installed("isik.django.apps.attachments"):
        problems.append(
            _("%(field)s shows attachments, and isik.django.apps.attachments isn't installed.") % {"field": where}
        )
    return problems


@isik_check(Check.RICH_TEXT, Tags.models)
def every_rich_text_field_can_work(options, **kwargs):
    """A rich text field checks each document against its format, and writes the attachments it shows."""
    hint = _("See RichTextField (isik.django.apps.common.db.richtext).")
    return [Error(problem, hint=hint, id="isik.E032") for problem in rich_text_problems()]


def reference_problems():
    """Each registered rich text reference, and each field taking references, that can't work - one sentence each."""
    fields = sys.modules.get("isik.django.apps.common.db.richtext.fields")
    if fields is None:
        return []
    from isik.django.apps.common.db.richtext.references import declaration_problems, field_problems

    problems = declaration_problems()
    for model in apps.get_models():
        for field in model._meta.fields:
            if isinstance(field, fields.RichTextField) and field.takes_references:
                problems.extend(field_problems(f"{model._meta.label}.{field.name}", field))
    return problems


@isik_check(Check.REFERENCES, Tags.models)
def every_reference_can_work(options, **kwargs):
    """A rich text reference can be found, searched and shown - and a field taking it can be typed in."""
    hint = _("See references.py (isik.django.apps.common.db.richtext).")
    found = [Error(problem, hint=hint, id="isik.E037") for problem in reference_problems()]
    if "isik.django.apps.common.db.richtext.references" in sys.modules:
        from isik.django.apps.common.db.richtext.references import declaration_warnings

        found.extend(Warning(warning, hint=hint, id="isik.W011") for warning in declaration_warnings())
    return found


@isik_check(Check.META_INHERITANCE, Tags.models)
def every_meta_inherits_its_bases(options, **kwargs):
    """A model's own Meta replaces an abstract base's whole, unless it inherits it."""
    from isik.django.apps.common.db.models import meta_inheritance_problems

    hint = _("See meta_inheritance_problems() (isik.django.apps.common.db.models).")
    return [
        Error(problem, hint=hint, id="isik.E020") for problem in meta_inheritance_problems(_project_configs(options))
    ]


@isik_check(Check.CONSTRAINT_MESSAGES, Tags.models)
def every_constraint_says_what_it_refuses(options, **kwargs):
    """A constraint refusing a write with its name leaves every caller to explain it again."""
    from isik.django.apps.common.db.constraints import violation_message_problems

    hint = _("See NoViolationMessage (isik.django.apps.common.db).")
    return [
        Error(problem, hint=hint, id="isik.E021") for problem in violation_message_problems(_project_configs(options))
    ]


@isik_check(Check.LABELS)
def every_declaration_says_what_it_is(options, **kwargs):
    """A kind, feature or setting a client can only show by its name - an API that needs the project's code to read."""
    # Each app's own, read only where it's installed - importing one that isn't would load its models.
    problems = [
        problem
        for app, find in (
            ("isik.django.apps.notifications", "isik.django.apps.notifications.checks.kind_text_problems"),
            ("isik.django.apps.features", "isik.django.apps.features.checks.text_problems"),
        )
        if apps.is_installed(app)
        for problem in import_string(find)()
    ]
    hint = _("Declare a label (and a message, for a kind sent to the inbox) - see KindText.")
    return [Error(problem, hint=hint, id="isik.E016") for problem in problems]


@isik_check(Check.EXEMPTIONS)
def every_exemption_is_seen(options, **kwargs):
    """An exemption loading the project didn't run is one `manage.py exemptions` can't list."""
    from isik.django.apps.common.exemptions import unimported_project_exemption_types, unseen_project_exemptions

    hint = _("Make it where loading the project runs it - see manage.py exemptions.")
    urlconfs = options[CheckOption.URLCONFS]
    unseen = [
        _("%(file)s:%(line)s makes an exemption through %(name)s that loading the project didn't.")
        % {"file": file, "line": line, "name": name}
        for file, line, name in unseen_project_exemptions(urlconfs)
    ]
    unimported = [
        _("%(file)s:%(line)s declares %(name)s, which loading the project didn't import.")
        % {"file": file, "line": line, "name": name}
        for file, line, name in unimported_project_exemption_types(urlconfs)
    ]
    return [Error(problem, hint=hint, id="isik.E009") for problem in unseen + unimported]


@isik_check(Check.DOCUMENTATION)
def every_field_says_what_it_holds(options, **kwargs):
    """A field without help_text or db_comment leaves its next reader to guess - see `documentation_problems()`."""
    from isik.django.apps.common.db.documentation import documentation_problems

    hint = _(
        "A field a library's abstract base declares is described with redeclare() (isik.django.apps.common.db); "
        "ISIK['DJANGO']['CHECKS'][Check.DOCUMENTATION] says which fields are checked at all."
    )
    return [
        Error(problem, hint=hint, id="isik.E010")
        for problem in documentation_problems(
            _project_configs(options),
            inherited_from_libraries=options[CheckOption.INHERITED_FROM_LIBRARIES],
        )
    ]


@isik_check(Check.NOT_ATOMIC)
def every_view_outside_the_transaction_says_why(options, **kwargs):
    """A view served outside `ATOMIC_REQUESTS` loses every rollback - see `not_atomic()`."""
    if not _views_installed():
        return []
    from isik.django.apps.common.atomic import not_atomic_problems

    hint = _("See not_atomic() (isik.django.apps.common.atomic).")
    return [Error(problem, hint=hint, id="isik.E011") for problem in not_atomic_problems(options[CheckOption.URLCONFS])]


@isik_check(Check.KEPT_FIELD_CONDITIONS)
def no_trigger_condition_compares_a_kept_field(options, **kwargs):
    """A condition comparing version or updated_at sees every change as one to them - see `db/conditions.py`."""
    from isik.django.apps.common.db.conditions import kept_field_condition_problems

    hint = _("See AnyChange and its siblings (isik.django.apps.common.db.conditions), which leave them out.")
    return [
        Error(problem, hint=hint, id="isik.E013")
        for problem in kept_field_condition_problems(_project_configs(options))
    ]
