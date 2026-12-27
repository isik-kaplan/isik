"""
The tasks a project runs, each declared once - its own with `declare_task()`, a library's with `adopt_task()`:

    from isik.django.apps.tasks.declarations import NOTHING_DONE, STARTER_ONLY, adopt_task, declare_task
    from isik.django.permissions import any_of

    @declare_task(
        "people.export",
        title=_("Export people"),
        secret=[],
        may_start=Permission.USERS_EXPORT_PEOPLE,
        may_download=STARTER_ONLY,
        files=True,
        keep_files_for=timedelta(days=7),
        one_at_a_time=True,
    )
    def export_people(columns):
        ...

    adopt_task("allauth.send_mail", title=_("Send a sign-in email"), secret=["key"], log=Log.FAILURES)

A run is written down as its task's `log` says (`Log`), with its input - each argument by name, those in `secret`
hidden - who started it and how. `secret` is required, an empty list where nothing is: a task nobody declared has its
input hidden whole. A run that had nothing to do returns `NOTHING_DONE` - `done_or_nothing()` gives it for counts
all zero.
"""

import inspect
from dataclasses import dataclass, field
from datetime import timedelta
from importlib import import_module

from celery import shared_task
from django.core.exceptions import ImproperlyConfigured

from isik._internal.translation import gettext as _
from isik.django.apps.tasks import conf
from isik.django.apps.tasks.choices import Log
from isik.django.permissions import Requirement, requirement_of


class _NothingDone:
    def __repr__(self):
        return "NOTHING_DONE"

    # kombu's JSON encoder calls this, so a result backend stores null.
    def __json__(self):
        return None


# What a run returns that had nothing to do - a sweep finding nothing due.
NOTHING_DONE = _NothingDone()


def done_or_nothing(found):
    """
    `found` - a count, a tuple of counts or a dict of them - as it is where any is non-zero, else `NOTHING_DONE`.
    """
    counts = found.values() if isinstance(found, dict) else found if isinstance(found, tuple) else (found,)
    return found if any(counts) else NOTHING_DONE


class _StarterOnly:
    def __repr__(self):
        return "STARTER_ONLY"


# `may_download=STARTER_ONLY`: the person who started a run alone downloads its file - no permission lets another.
STARTER_ONLY = _StarterOnly()

# What a hidden value is written down as - a secret argument, wherever its value shows, and an undeclared task's.
HIDDEN = "[hidden]"


class _Marker:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


# `one_at_a_time=`: no start while a run of the task is unfinished anywhere - or one its starter started; or, given
# argument names, one with the same values of them.
EVERYWHERE = _Marker("EVERYWHERE")
PER_PERSON = _Marker("PER_PERSON")


@dataclass(frozen=True)
class Bounds:
    """The least and most a period staff set may be - each a timedelta, or None for no bound that way."""

    least: timedelta = None
    most: timedelta = None

    def holds(self, value):
        """Whether `value` - a timedelta, or None for forever - is within them."""
        if value is None:
            return self.most is None
        return (self.least is None or value >= self.least) and (self.most is None or value <= self.most)


@dataclass(frozen=True)
class TaskDeclaration:
    """One declared task. Built by `declare_task()` or `adopt_task()`, not by hand."""

    name: str
    title: str
    secret: tuple
    description: str = ""
    adopted: bool = False
    may_start: Requirement = None
    may_start_if: object = None
    may_see: Requirement = None
    may_cancel: Requirement = None
    may_download: object = STARTER_ONLY
    may_configure: Requirement = None
    one_at_a_time: object = None
    log: str = Log.ALWAYS
    log_choices: tuple = (Log.ALWAYS, Log.WHEN_USEFUL)
    keep_runs_for: timedelta = None
    keep_runs_for_bounds: Bounds = field(default_factory=Bounds)
    files: bool = False
    keep_files_for: timedelta = None
    keep_files_for_bounds: Bounds = field(default_factory=Bounds)
    locked: bool = False
    keep_run_forever: bool = False
    on_done: object = None
    on_failed: object = None

    def hidden_input(self, task, args, kwargs):
        """
        The run's input as it's written down: each argument by name, JSON as it is or its text, those in `secret`
        hidden.
        """
        return {
            name: HIDDEN if name in self.secret else json_safe(value)
            for name, value in arguments(task, args, kwargs).items()
        }


def arguments(task, args, kwargs):
    """
    `args` and `kwargs` of a call of `task` by argument name - those its `**kwargs` takes by their own, and, where
    its signature doesn't take them, or there's no task to read, positional ones by place.
    """
    if task is not None:
        signature = inspect.signature(task.run)
        try:
            bound = signature.bind_partial(*args, **kwargs).arguments
        except TypeError:
            pass
        else:
            named = {}
            for name, value in bound.items():
                kind = signature.parameters[name].kind
                if kind is inspect.Parameter.VAR_KEYWORD:
                    named.update(value)
                elif kind is inspect.Parameter.VAR_POSITIONAL:
                    named.update({str(index): each for index, each in enumerate(value)})
                else:
                    named[name] = value
            return named
    return {**{str(index): value for index, value in enumerate(args)}, **kwargs}


def json_safe(value):
    """`value` as JSON holds it: itself where it's a JSON value, its text where it isn't."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [json_safe(each) for each in value]
    if isinstance(value, dict):
        return {str(key): json_safe(each) for key, each in value.items()}
    return str(value)


# Every declared task, by its Celery name.
declared = {}


def _requirement(value):
    return None if value is None else requirement_of(value)


def _declaration(name, *, title, secret, adopted, **options):
    if name in declared:
        raise ImproperlyConfigured(_("A task called %(name)s is declared already.") % {"name": name})
    if secret is None:
        raise ImproperlyConfigured(
            _("%(name)s declares no secret= - name the arguments to hide, or give [] for none.") % {"name": name}
        )
    for key in ("may_start", "may_see", "may_cancel", "may_configure"):
        options[key] = _requirement(options.get(key))
    if options.get("may_download", STARTER_ONLY) is not STARTER_ONLY:
        options["may_download"] = _requirement(options["may_download"])
    one = options.get("one_at_a_time")
    if isinstance(one, (list, tuple)) and one and all(isinstance(each, str) for each in one):
        options["one_at_a_time"] = tuple(one)
    elif one not in (None, EVERYWHERE, PER_PERSON):
        raise ImproperlyConfigured(
            _("%(name)s's one_at_a_time is EVERYWHERE, PER_PERSON or argument names.") % {"name": name}
        )
    for key in ("keep_runs_for_bounds", "keep_files_for_bounds"):
        if key in options and not isinstance(options[key], Bounds):
            options[key] = Bounds(*options[key])
    if "log_choices" not in options:
        # A run a person may start, or a file it keeps, has to be found again whatever it comes to.
        findable = options.get("files") or options.get("may_start") is not None
        options["log_choices"] = (
            (Log.ALWAYS, Log.WHEN_USEFUL) if findable else (Log.ALWAYS, Log.WHEN_USEFUL, Log.FAILURES)
        )
    declaration = TaskDeclaration(name=name, title=title, secret=tuple(secret), adopted=adopted, **options)
    _refuse_contradictions(declaration)
    declared[name] = declaration
    return declaration


def _refuse_contradictions(declaration):
    findable = declaration.files or declaration.may_start is not None
    for log in (declaration.log, *declaration.log_choices):
        if log in (Log.NEVER, Log.FAILURES) and findable:
            raise ImproperlyConfigured(
                _("%(name)s keeps %(log)s runs, so it can't take files= or may_start= - a run nobody can find.")
                % {"name": declaration.name, "log": log}
            )
    if Log.NEVER in declaration.log_choices:
        raise ImproperlyConfigured(
            _("%(name)s lets staff choose Log.NEVER - only code keeps no runs.") % {"name": declaration.name}
        )
    for period, bounds in (
        ("keep_runs_for", declaration.keep_runs_for_bounds),
        ("keep_files_for", declaration.keep_files_for_bounds),
    ):
        if not bounds.holds(getattr(declaration, period)):
            raise ImproperlyConfigured(
                _("%(name)s's %(period)s is outside its own bounds.") % {"name": declaration.name, "period": period}
            )


def declare_task(name, *, title, secret, celery=None, **options):
    """
    Declares the decorated function the task `name`: a Celery task (`shared_task(name=name, **celery)` - `bind`,
    `max_retries`, `time_limit` and the rest), written down as below. Returns the Celery task.

    - `title`, `description` - what staff see it as.
    - `secret` - the arguments whose values are never written down: required, [] for none.
    - `may_start` - what a person must hold to start it by hand (a permission's name, a list of them - all of
      them - or `all_of`/`any_of`); None, nobody starts it by hand. `may_start_if(user, kwargs) -> bool`, asked
      after it - of a superuser too.
    - `may_see`, `may_cancel` - what lets a person see, or cancel, runs others started; a starter always may their
      own. Unset, `MAY_SEE` and `MAY_CANCEL` - nobody, where those are unset too. `may_download` - `STARTER_ONLY`
      (the default), or what lets a person download a run's file.
    - `may_configure` - what lets a person change its `log`, `keep_runs_for` and `keep_files_for` within the
      declaration's `log_choices` and bounds; unset, `MAY_CONFIGURE`; nobody at all where `locked`.
    - `one_at_a_time` - a start is refused while a run of it is unfinished: `EVERYWHERE`, `PER_PERSON` (one the
      same person started), or argument names (one with the same values of them) - a superuser's too.
    - `log` - a `Log`, `ALWAYS` unless given; `log_choices`, the Logs staff may choose instead - `ALWAYS`,
      `WHEN_USEFUL` and `FAILURES` unless given, never `NEVER`. `NEVER` and `FAILURES` refuse `files` and
      `may_start`, and are no choice beside them.
    - `keep_runs_for`, `keep_files_for` - how long a finished run, and its file, are kept; None, forever.
      `keep_run_forever` - no run of it is ever deleted.
    - `files` - whether a run may keep a file (`runs.attach_file()`).
    - `on_done(run)`, `on_failed(run)` - called in the worker once a run ends, its row written.
    """

    def register(function):
        task = shared_task(name=name, **(celery or {}))(function)
        _declaration(name, title=title, secret=secret, adopted=False, **options)
        return task

    return register


def adopt_task(name, *, title, secret, **options):
    """
    Declares a Celery task a library declares, by its name - written down as `declare_task()` does, with the same
    options, but for Celery's. Returns the declaration.
    """
    return _declaration(name, title=title, secret=secret, adopted=True, **options)


def declaration_of(name):
    """`name`'s declaration - None for a task nobody declared."""
    return declared.get(name)


def may(name, rule):
    """
    What a person must hold to `rule` - "may_see", "may_cancel" or "may_configure" - `name`'s runs: its
    declaration's, else the project's `MAY_SEE`, `MAY_CANCEL` or `MAY_CONFIGURE`. None, nobody but a run's starter.
    A task nobody declared is configured by nobody.
    """
    declaration = declaration_of(name)
    if declaration is None and rule == "may_configure":
        return None
    own = getattr(declaration, rule, None)
    if own is not None:
        return own
    fallback = conf.setting(rule.upper())
    return None if fallback is None else requirement_of(fallback)


def import_declarations_module():
    """Imports `DECLARATIONS`, the module declaring the project's tasks - where it's named."""
    path = conf.setting("DECLARATIONS")
    if path:
        import_module(path)
