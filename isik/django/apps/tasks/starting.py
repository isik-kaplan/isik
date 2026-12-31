"""
Starting a declared task by hand, and what a person may do with its runs:

    run = start("people.export", by=request.user, kwargs={"columns": [...]}, via="app")
    run = start_as_system("people.export", kwargs={...}, via="command")

`start()` holds the declaration's rules: `may_start` (a superuser holds every permission), then `may_start_if` and
`one_at_a_time`, which hold for a superuser too - and takes the run's own `keep_files_for`. `start_as_system()`
holds none. Either writes the run, queued, and sends the task once the transaction commits.
"""

from celery import current_app
from celery.utils import uuid
from django.db import transaction
from django.utils import timezone

from isik._internal.translation import gettext as _
from isik.django.apps.tasks import conf
from isik.django.apps.tasks.choices import UNFINISHED, RunAction, RunState
from isik.django.apps.tasks.declarations import HIDDEN, PER_PERSON, STARTER_ONLY, declaration_of, json_safe, may
from isik.django.apps.tasks.runs import BY_HAND_HEADER, PARTITION_HEADER, TASKS_OWN, new_run, task_row
from isik.django.apps.tasks.starters import STARTER_HEADER, Starter, person
from isik.django.apps.tasks.swapping import get_run_model


class Refused(Exception):
    """Why a person may not do something to a task or run - its `code`, and the requirement they lack, if one."""

    def __init__(self, message, *, code, missing=None):
        super().__init__(message)
        self.code, self.missing = code, missing


def _declared(name):
    declaration = declaration_of(name)
    if declaration is None:
        raise Refused(_("No task called %(name)s is declared.") % {"name": name}, code="task_unknown")
    return declaration


def _lacking(requirement, user, code, message):
    if requirement is None:
        raise Refused(message, code=code)
    if not requirement.held_by(user):
        raise Refused(message, code=code, missing=requirement.missing(user))


def check_start(name, user, kwargs):
    """Raises `Refused` where `user` may not start `name` with `kwargs` - else returns its declaration."""
    declaration = _declared(name)
    _lacking(declaration.may_start, user, "start_not_allowed", _("You may not start %(name)s.") % {"name": name})
    if declaration.may_start_if is not None and not declaration.may_start_if(user, kwargs):
        raise Refused(_("%(name)s can't be started with this now.") % {"name": name}, code="start_refused")
    return declaration


def start(name, *, by, kwargs=None, via, impersonator=None, keep_files_for=TASKS_OWN):
    """
    Starts `name` for `by` - who acted as them, where somebody did: `impersonator` - from `via`, refused with
    `Refused` where the declaration doesn't let them. `keep_files_for`: how long the run's file is kept, within its
    task's bounds - a timedelta, or None for forever. Returns the run.
    """
    kwargs = kwargs or {}
    declaration = check_start(name, by, kwargs)
    keep = _kept_for(declaration, keep_files_for)
    person_id, person_name = person(by)
    impersonator_id, impersonator_name = person(impersonator)
    starter = Starter(
        via=via,
        person_id=person_id,
        person_name=person_name,
        impersonator_id=impersonator_id,
        impersonator_name=impersonator_name,
    )
    return _start(name, kwargs, starter, one_at_a_time=declaration.one_at_a_time, keep=keep)


def _kept_for(declaration, keep_files_for):
    if keep_files_for is TASKS_OWN:
        return {}
    if not declaration.files:
        raise Refused(_("%(name)s keeps no file.") % {"name": declaration.name}, code="keeps_no_file")
    if not declaration.keep_files_for_bounds.holds(keep_files_for):
        raise Refused(
            _("%(name)s doesn't keep a file that long, or that short.") % {"name": declaration.name},
            code="keep_files_for_refused",
        )
    return {"keep_file_for": keep_files_for, "keep_file_forever": keep_files_for is None}


def start_as_system(name, *, kwargs=None, via="code"):
    """Starts `name` with no person and no rule held. Returns the run."""
    _declared(name)
    return _start(name, kwargs or {}, Starter(via=via), one_at_a_time=None, keep={})


def _under_way(name, one_at_a_time, starter, kwargs):
    runs = get_run_model()._default_manager.filter(task_name=name, state__in=UNFINISHED)
    if one_at_a_time is PER_PERSON:
        runs = runs.filter(person_id=starter.person_id)
    elif isinstance(one_at_a_time, tuple):
        runs = runs.filter(**{f"input__{each}": json_safe(kwargs.get(each)) for each in one_at_a_time})
    return runs.exists()


def _start(name, kwargs, starter, *, one_at_a_time, keep):
    partition_of = conf.setting("PARTITION")
    partition = partition_of() if partition_of is not None else None
    with transaction.atomic():
        row = task_row(name)
        # Held while the run is written, so two starts of a task one at a time can't both find none unfinished.
        type(row)._default_manager.select_for_update().get(pk=row.pk)
        if one_at_a_time is not None and _under_way(name, one_at_a_time, starter, kwargs):
            raise Refused(_("A run of %(name)s is under way.") % {"name": name}, code="task_running")
        run = new_run(name, uuid(), starter, kwargs=kwargs, partition=partition, queued_at=timezone.now(), **keep)
        run.save()
        headers = {STARTER_HEADER: starter.as_header(), PARTITION_HEADER: partition, BY_HAND_HEADER: True}
        transaction.on_commit(lambda: current_app.send_task(name, kwargs=kwargs, task_id=run.task_id, headers=headers))
    return run


def started_by(run, user):
    """Whether `user` started `run`."""
    return run.person_id is not None and run.person_id == person(user)[0]


def check_see(run, user):
    """Raises `Refused` where `user` may not see `run`: they started it, or hold its task's `may_see`."""
    if started_by(run, user):
        return
    _lacking(may(run.task_name, "may_see"), user, "run_not_visible", _("You may not see this run."))


def _check_cancel(run, user):
    if not started_by(run, user):
        _lacking(may(run.task_name, "may_cancel"), user, "cancel_not_allowed", _("You may not cancel this run."))
    allows = conf.setting("MAY_CANCEL_IF")
    if allows is not None and not allows(run, user):
        raise Refused(_("This run can't be cancelled by you."), code="cancel_refused")
    if run.state not in UNFINISHED:
        raise Refused(_("The run is finished."), code="run_finished")


def cancel(run, user):
    """
    Cancels `run` for `user` - who started it, or holds its task's `may_cancel` - where the project's
    `MAY_CANCEL_IF(run, user)`, if set, allows it. A queued run ends cancelled now; a
    running one at its next `progress()`. Refused for a finished run. Returns the run.
    """
    _check_cancel(run, user)
    runs = get_run_model()._default_manager.filter(pk=run.pk, state__in=UNFINISHED)
    now = timezone.now()
    if not runs.update(cancel_asked_at=now):
        raise Refused(_("The run is finished."), code="run_finished")
    if runs.filter(state=RunState.QUEUED).update(state=RunState.CANCELLED, finished_at=now):
        current_app.control.revoke(run.task_id)
    run.refresh_from_db()
    return run


def _check_run_again(run, user):
    if run.input_hidden or HIDDEN in (run.input or {}).values():
        raise Refused(_("This run's input is hidden, so it can't be run again."), code="input_hidden")
    check_start(run.task_name, user, run.input or {})


def run_again(run, user, *, via, impersonator=None):
    """
    Starts `run`'s task again for `user` - who acted as them: `impersonator` - with its input, refused where any of
    it is hidden, or `user` may not start it. Returns the new run.
    """
    _check_run_again(run, user)
    return start(run.task_name, by=user, kwargs=run.input or {}, via=via, impersonator=impersonator)


def check_download(run, user):
    """Raises `Refused` where `user` may not download `run`'s file, or it has none."""
    if not run.file:
        raise Refused(_("This run keeps no file."), code="no_file")
    declaration = declaration_of(run.task_name)
    may = declaration.may_download if declaration is not None else STARTER_ONLY
    if started_by(run, user):
        return
    if may is STARTER_ONLY:
        raise Refused(_("Only who started it downloads its file."), code="download_not_allowed")
    _lacking(may, user, "download_not_allowed", _("You may not download this run's file."))


def may_do(run, user):
    """What `user` may do to `run` now, by the checks the actions hold: of "cancel", "run_again" and "download"."""
    checks = {
        RunAction.CANCEL: lambda: _check_cancel(run, user),
        RunAction.RUN_AGAIN: lambda: _check_run_again(run, user),
        RunAction.DOWNLOAD: lambda: check_download(run, user),
    }
    allowed = []
    for name, check in checks.items():
        try:
            check()
        except Refused:
            continue
        allowed.append(str(name))
    return allowed
