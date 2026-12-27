"""
Each run written down as Celery sends and runs it - from its signals, which the app connects - as its task's `Log`
says:

- `ALWAYS` - from when it's sent, every state after.
- `WHEN_USEFUL` - once it ends, unless it returned `NOTHING_DONE`; from when it's sent where a person started it.
- `FAILURES` - once it fails.
- `NEVER` - not at all.

`before_task_publish` gives the message its starter (`starters.starter_for()`) and partition, so a retry and every
task it sends keep them. Inside a run, `progress()` says how far it is - and stops it with `Cancelled` once a cancel
was asked - and `attach_file()` keeps a file of it.
"""

import logging

from celery import current_app, current_task
from django.core.files.base import ContentFile, File
from django.db import transaction
from django.utils import timezone

from isik._internal.translation import gettext as _
from isik.django.apps.tasks import conf
from isik.django.apps.tasks.choices import FINISHED, UNFINISHED, Log, RunState
from isik.django.apps.tasks.declarations import HIDDEN, NOTHING_DONE, arguments, declaration_of, json_safe
from isik.django.apps.tasks.starters import STARTER_HEADER, Starter, starter_for
from isik.django.apps.tasks.swapping import get_run_model, get_task_model


logger = logging.getLogger(__name__)

PARTITION_HEADER = "isik_task_partition"
# A run a person started by hand - written from when it's sent, whatever its Log.
BY_HAND_HEADER = "isik_task_by_hand"


# `attach_file(keep_for=)` unset: kept as its starter chose, else as its task keeps files.
TASKS_OWN = object()


class Cancelled(Exception):
    """Raised by `progress()` in a run somebody asked to stop - the run ends cancelled."""


def _runs():
    return get_run_model()._default_manager


def task_row(name):
    """`name`'s task row - written, undeclared, for a task first seen run."""
    row, _created = get_task_model()._default_manager.get_or_create(name=name)
    return row


def effective_log(name, row=None):
    """
    The Log of `name`'s runs: staff's choice on its row, where the declaration lets them choose and isn't locked;
    else the declaration's; for a task nobody declared, `UNDECLARED`.
    """
    declaration = declaration_of(name)
    if declaration is None:
        return conf.setting("UNDECLARED")
    row = row if row is not None else get_task_model()._default_manager.filter(name=name).first()
    chosen = None if row is None or declaration.locked else row.log
    return chosen if chosen in declaration.log_choices else declaration.log


FOREVER = {"keep_runs_for": "keep_runs_forever", "keep_files_for": "keep_files_forever"}


def effective_period(name, period, row=None):
    """
    `keep_runs_for` or `keep_files_for` of `name` now - a timedelta, or None for forever: staff's within the bounds,
    unless locked - their forever where the bounds allow it - else the declaration's.
    """
    declaration = declaration_of(name)
    if declaration is None:
        return None
    row = row if row is not None else get_task_model()._default_manager.filter(name=name).first()
    bounds = getattr(declaration, f"{period}_bounds")
    if row is not None and not declaration.locked:
        if getattr(row, FOREVER[period]) and bounds.holds(None):
            return None
        chosen = getattr(row, period)
        if chosen is not None and bounds.holds(chosen):
            return chosen
    return getattr(declaration, period)


def input_of(name, args, kwargs):
    """(input, hidden) of a run of `name` given `args` and `kwargs`."""
    declaration = declaration_of(name)
    if declaration is None:
        return None, True
    return declaration.hidden_input(current_app.tasks.get(name), args, kwargs), False


def new_run(name, task_id, starter, *, args=(), kwargs=None, partition=None, parent_task_id=None, **fields):
    """A run of `name` not yet saved - its starter, input and where it's kept filled in."""
    task_input, hidden = input_of(name, args, kwargs or {})
    declaration = declaration_of(name)
    return get_run_model()(
        task_name=name,
        task_id=task_id,
        parent_task_id=parent_task_id,
        partition=partition,
        via=starter.via,
        schedule=starter.schedule,
        person_id=starter.person_id,
        person_name=starter.person_name,
        impersonator_id=starter.impersonator_id,
        impersonator_name=starter.impersonator_name,
        input=task_input,
        input_hidden=hidden,
        keep_forever=bool(declaration and declaration.keep_run_forever),
        **fields,
    )


def published(sender=None, headers=None, body=None, **kwargs):
    """`before_task_publish`'s receiver: gives the message its starter and partition, and writes it down if due."""
    name, task_id = headers["task"], headers["id"]
    running = current_task if current_task and current_task.request.id else None
    starter = starter_for(headers, running)
    headers[STARTER_HEADER] = starter.as_header()
    if PARTITION_HEADER not in headers:
        partition_of = conf.setting("PARTITION")
        headers[PARTITION_HEADER] = partition_of() if partition_of is not None else None
    log = effective_log(name)
    if log == Log.ALWAYS or (log == Log.WHEN_USEFUL and headers.get(BY_HAND_HEADER)):
        args, task_kwargs = (body[0], body[1]) if isinstance(body, (list, tuple)) else ((), {})
        task_row(name)
        if not _runs().filter(task_id=task_id).exists():
            new_run(
                name,
                task_id,
                starter,
                args=args,
                kwargs=task_kwargs,
                partition=headers[PARTITION_HEADER],
                parent_task_id=headers.get("parent_id"),
                queued_at=timezone.now(),
            ).save()


def _sent_with(task):
    headers = task.request.headers or {}
    starter = headers.get(STARTER_HEADER)
    return (
        Starter.from_header(starter) if starter else starter_for(headers),
        headers.get(PARTITION_HEADER),
        task.request.parent_id,
    )


def _written(task, **fields):
    """The run of `task`, a worker's request, with `fields` - written now if it wasn't - or None for a finished one."""
    run = _runs().filter(task_id=task.request.id).first()
    if run is None:
        starter, partition, parent = _sent_with(task)
        task_row(task.name)
        run = new_run(
            task.name,
            task.request.id,
            starter,
            args=task.request.args or (),
            kwargs=task.request.kwargs or {},
            partition=partition,
            parent_task_id=parent,
        )
    elif run.state in FINISHED:
        return None
    for name, value in fields.items():
        setattr(run, name, value)
    run.save()
    return run


def started(sender=None, task_id=None, task=None, **kwargs):
    """`task_prerun`'s receiver: the run is running - written now where its Log keeps every run."""
    log = effective_log(task.name)
    if log == Log.NEVER:
        return
    if log == Log.ALWAYS or _runs().filter(task_id=task_id, state__in=UNFINISHED).exists():
        run = _written(task, state=RunState.RUNNING, started_at=timezone.now())
        if run is not None:
            _runs().filter(pk=run.pk).update(attempts=run.attempts + 1)


def _state_of(state, retval):
    if state == "SUCCESS":
        return RunState.NOTHING_DONE if retval is NOTHING_DONE else RunState.SUCCEEDED
    if state == "RETRY":
        return RunState.RETRYING
    return RunState.CANCELLED if isinstance(retval, Cancelled) else RunState.FAILED


def _kept(log, state, written):
    if log == Log.ALWAYS or written:
        return True
    if log == Log.WHEN_USEFUL:
        return state in FINISHED and state != RunState.NOTHING_DONE
    return log == Log.FAILURES and state == RunState.FAILED


def finished(sender=None, task_id=None, task=None, retval=None, state=None, **kwargs):
    """`task_postrun`'s receiver: what the run came to, written as its Log says - and its task's callbacks called."""
    log = effective_log(task.name)
    if log == Log.NEVER:
        return
    run_state = _state_of(state, retval)
    if not _kept(log, run_state, _runs().filter(task_id=task_id).exists()):
        return
    fields = {"state": run_state}
    if run_state in FINISHED:
        fields["finished_at"] = timezone.now()
    declaration = declaration_of(task.name)
    if isinstance(retval, BaseException):
        fields["error"] = _error(retval, declaration, task)
    elif run_state == RunState.SUCCEEDED:
        fields["result"] = HIDDEN if declaration is None else _hidden(json_safe(retval), _secrets(declaration, task))
    run = _written(task, **fields)
    if run is None or declaration is None:
        return
    callback = {RunState.SUCCEEDED: declaration.on_done, RunState.NOTHING_DONE: declaration.on_done}.get(
        run_state, declaration.on_failed if run_state == RunState.FAILED else None
    )
    if callback is not None:
        try:
            callback(run)
        except Exception:
            # The run ended as written; what its callback did after is the project's to read in the log.
            logger.exception("%s's callback failed for run %s.", task.name, run.task_id)


def _secrets(declaration, task):
    """The values of `task`'s secret arguments, as text - what's hidden wherever it shows."""
    bound = arguments(task, task.request.args or (), task.request.kwargs or {})
    return [str(value) for name, value in bound.items() if name in declaration.secret and value not in (None, "")]


def _hidden(value, secrets):
    """`value` - JSON - with each of `secrets` in its text hidden."""
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, HIDDEN)
        return value
    if isinstance(value, list):
        return [_hidden(each, secrets) for each in value]
    if isinstance(value, dict):
        return {key: _hidden(each, secrets) for key, each in value.items()}
    return value


def _error(error, declaration, task):
    """What `error` is written down as: its class and message - its class alone for a task nobody declared."""
    name, message = type(error).__name__, str(error)
    if declaration is None or not message:
        return name
    return f"{name}: {_hidden(message, _secrets(declaration, task))}"


def revoked(sender=None, request=None, **kwargs):
    """`task_revoked`'s receiver: a run revoked before it ended is cancelled."""
    _runs().filter(task_id=request.id, state__in=UNFINISHED).update(
        state=RunState.CANCELLED, finished_at=timezone.now()
    )


def current_run():
    """The run the task running here is - None outside one, or for a run not written down."""
    if not current_task or not current_task.request.id:
        return None
    return _runs().filter(task_id=current_task.request.id).first()


def progress(done, total=None, note=""):
    """
    Says how far the run running here is - `done` of `total`, and `note` - and raises `Cancelled` once somebody asked
    it to stop: a run stops where it says how far it is. Nothing outside a written-down run.
    """
    run = current_run()
    if run is None:
        return
    if run.cancel_asked_at is not None or run.state in FINISHED:
        raise Cancelled(_("%(task)s was asked to stop.") % {"task": run.task_name})
    _runs().filter(pk=run.pk).update(progress_done=done, progress_total=total, progress_note=note[:255])


def attach_file(content, name, *, keep_for=TASKS_OWN):
    """
    Keeps `content` - a File, bytes or text - as the run's file, called `name`, in `STORAGE`: for `keep_for` - a
    timedelta, or None for forever, within its task's bounds - else as long as its starter chose, else its task's
    `keep_files_for`. The run is written down now if it wasn't. Refused for a task not declared with `files`.
    """
    declaration = declaration_of(current_task.name) if current_task else None
    if declaration is None or not declaration.files:
        raise ValueError(_("Only a run of a task declared with files= keeps a file."))
    if keep_for is not TASKS_OWN and not declaration.keep_files_for_bounds.holds(keep_for):
        raise ValueError(_("%(name)s doesn't keep a file that long, or that short.") % {"name": declaration.name})
    if not isinstance(content, File):
        content = ContentFile(content.encode() if isinstance(content, str) else content)
    run = _written(current_task)
    if keep_for is not TASKS_OWN:
        keep = keep_for
    elif run.keep_file_forever or run.keep_file_for is not None:
        keep = run.keep_file_for
    else:
        keep = effective_period(run.task_name, "keep_files_for")
    run.file.save(name, content, save=False)
    run.file_expires_at = None if keep is None else timezone.now() + keep
    run.save()
    return run


def forget_person(person_id):
    """
    Takes the person `person_id` off every run they started, or acted as somebody in - their pk and name - and, where
    `FORGET` is set, what `FORGET(run, person_id)` answers of a run they started: {"input": ..., "result": ...}.
    Called for an account deleted (`account_deleted`). Returns how many runs named them.
    """
    person_id = str(person_id)
    forget = conf.setting("FORGET")
    with transaction.atomic():
        started_runs = list(_runs().filter(person_id=person_id))
        for run in started_runs:
            changes = forget(run, person_id) if forget is not None else {}
            for name in ("input", "result"):
                if name in changes:
                    setattr(run, name, changes[name])
            run.person_id, run.person_name = None, ""
            run.save(update_fields=["person_id", "person_name", "input", "result", "updated_at"])
        acted = _runs().filter(impersonator_id=person_id).update(impersonator_id=None, impersonator_name="")
    return len(started_runs) + acted


def account_deleted(sender=None, user_id=None, **kwargs):
    """`account_deleted`'s receiver."""
    forget_person(user_id)
