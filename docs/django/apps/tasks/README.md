# Tasks

`isik.django.apps.tasks` writes down each run of a project's Celery tasks: who started it and how, its input with
secrets hidden, how far it is, what it came to, and a file it keeps. Staff see the runs, and the people a task's
declaration lets start one by hand, cancel one, run one again and download its file. The project owns both models.

```python
INSTALLED_APPS = [..., "isik.django.apps.tasks"]
```

It needs the `tasks` extra: `isik[tasks]`.

## The setting

```python
ISIK["DJANGO"]["TASKS"] = {
    "TASK_MODEL": "jobs.Task",
    "RUN_MODEL": "jobs.TaskRun",
    "DECLARATIONS": "jobs.declared",
    "UNDECLARED": Log.FAILURES,
    "STORAGE": "private",
    "STARTER": "jobs.starters.starter",
    "PARTITION": "jobs.tenancy.current_schema",
    "LOST_AFTER": timedelta(hours=6),
    "FORGET": "jobs.forgetting.forget",
    "MAY_SEE": Permission.TASKS_SEE_RUNS,
    "MAY_CANCEL": Permission.TASKS_CANCEL_RUNS,
    "MAY_CONFIGURE": Permission.TASKS_CONFIGURE_TASKS,
}
```

- `TASK_MODEL`, `RUN_MODEL`: the project's models (below).
- `DECLARATIONS`: the module declaring the project's tasks, imported when the app is ready.
- `UNDECLARED`: the `Log` of a task nobody declared - a library's, or isik's own. Its runs are written with their
  input hidden whole.
- `STORAGE`: the alias in `STORAGES` a run's file is written to. Point it at a private storage.
- `STARTER(context) -> Starter`: who started a task sent outside a run, from the history context open where it's
  sent (`HistoryContextMiddleware`). `starters.starter_of_context` unless set: the context's user, via `"request"`,
  or nobody, via `"code"`.
- `PARTITION() -> str | None`: the partition a task is sent in - a schema, a tenant - kept on its run.
- `LOST_AFTER`: how long a run may go unchanged and unfinished before the clean-up calls it lost - a worker that
  stopped mid-run leaves one. Unset, never.
- `FORGET(run, person_id) -> {"input": ..., "result": ...}`: what a run an erased person started holds instead.
- `MAY_SEE`, `MAY_CANCEL`, `MAY_CONFIGURE`: what lets a person see, cancel, or configure the runs of a task whose
  declaration names nothing for it - a permission's name, a list of them (all of them), or `all_of()`/`any_of()`.
  `MAY_SEE` and `MAY_CANCEL` cover tasks nobody declared too; nobody configures those.
- `MAY_CANCEL_IF(run, user) -> bool`: asked once a person may cancel a run - by `may_cancel`/`MAY_CANCEL`, or as
  its starter - of a superuser and the starter too. False refuses the cancel, `cancel_refused`, and leaves
  `"cancel"` out of the run's `may`. It sees the run - its task, partition, starter.

A hook is a callable or its dotted path. `TASK_MODEL`, `RUN_MODEL` and `UNDECLARED` are required. `isik.E038`
(`Check.TASKS`) refuses keys it doesn't know, a missing required one, models not on the bases below, an
`UNDECLARED` that isn't a `Log`, a `STORAGE` not in `STORAGES`, and tasks keeping files with no `STORAGE`.

## The models

```python
from isik.django.apps.tasks.bases import AbstractTask, AbstractTaskRun


class Task(AbstractTask):
    pass


class TaskRun(AbstractTaskRun):
    pass
```

A `Task` row is one task by its Celery name, written after each `migrate` for every declared task: its `title`,
whether it's `declared`, `retired_at` once it no longer is, and staff's choices of its `log`, `keep_runs_for` and
`keep_files_for` (null: the declaration's) - and `keep_runs_forever`, `keep_files_forever` where they chose forever.

A `TaskRun` row is one run, by its Celery `task_id`, kept across retries:

- `task_name`, `parent_task_id` (the run that sent it), `partition`.
- `state`: `RunState` - queued, running, retrying, succeeded, nothing done, failed, cancelled or lost.
- `via`, `schedule`: how it was started - `"schedule"` naming the scheduled task, `"task"` from inside another run,
  `"request"`, `"code"`, or what the project names (`start(via=...)`).
- `person_id`, `person_name`: who started it; `impersonator_id`, `impersonator_name`: who acted as them. Values, not
  keys to the user model: a run outlives an account.
- `input`: each argument by name - those a `**kwargs` takes by their own - secrets `"[hidden]"`; `input_hidden`
  where it's hidden whole, for a task nobody declared. `result`, `error` (its class and message), `attempts`. A
  secret's value is hidden wherever it shows in a result or an error; a task nobody declared keeps its result
  hidden and its error's class alone.
- `progress_done`, `progress_total`, `progress_note`; `cancel_asked_at`.
- `file`, `file_expires_at`; `keep_file_for`, `keep_file_forever` - how long its starter chose to keep its file;
  `keep_forever`.
- `queued_at`, `started_at`, `finished_at`.

The database holds a run's rules: a run is deleted by the clean-up alone, and never one kept forever; a finished
run's record is kept as it ended, all but who started it, its input and result (which forgetting a person changes),
and its file; `finished_at` is set exactly when its state is finished. A task's `log` is never `NEVER` - only code
keeps no runs.

## Declaring a task

```python
from isik.django.apps.tasks.declarations import NOTHING_DONE, adopt_task, declare_task


@declare_task(
    "people.export",
    title=_("Export people"),
    secret=["token"],
    may_start=Permission.USERS_EXPORT_PEOPLE,
    may_see=Permission.USERS_SEE_EXPORTS,
    files=True,
    keep_files_for=timedelta(days=7),
    keep_files_for_bounds=(timedelta(days=1), timedelta(days=30)),
    one_at_a_time=True,
    celery={"max_retries": 3},
)
def export_people(columns, token=None):
    ...


adopt_task("allauth.send_mail", title=_("Send a sign-in email"), secret=["key"], log=Log.FAILURES)
```

`declare_task()` makes the function a Celery task by that name (`shared_task(name=name, **celery)`) and declares
it; `adopt_task()` declares a library's by its name. Either takes:

- `title`, `description`: what staff read.
- `secret`: the arguments never written down. Required - `[]` where there are none.
- `may_start`: what a person must hold to start it by hand - a permission's name, a list (all of them), or
  `all_of()`/`any_of()`. Unset, nobody starts it by hand. A superuser holds every permission.
- `may_start_if(user, kwargs) -> bool`: asked after `may_start`, of a superuser too.
- `may_see`, `may_cancel`: what lets a person see, or cancel, runs others started - unset, `MAY_SEE` and
  `MAY_CANCEL`. A run's starter always may.
- `may_download`: `STARTER_ONLY` (the default) - its starter alone downloads a run's file - or what lets a person.
- `may_configure`: what lets a person change its `log`, `keep_runs_for` and `keep_files_for`, within `log_choices`
  and the bounds - unset, `MAY_CONFIGURE`. `locked`: nobody changes them.
- `one_at_a_time`: a start is refused while a run is unfinished - a superuser's too: `EVERYWHERE`, `PER_PERSON`
  (one the same person started), or argument names (one started with the same values of them).
- `log`: a `Log` (below), `ALWAYS` unless given. `log_choices`: the Logs staff may choose instead - `ALWAYS` and
  `WHEN_USEFUL`, and `FAILURES` for a task nobody starts by hand and keeping no file, unless given.
- `keep_runs_for`, `keep_files_for`: how long a finished run, and its file, are kept - unset, forever - and
  `keep_runs_for_bounds`, `keep_files_for_bounds`: (least, most) staff may set them to, None for no bound that way.
  `keep_run_forever`: no run of it is ever deleted.
- `files`: whether a run keeps a file.
- `on_done(run)`, `on_failed(run)`: called in the worker as a run ends, its row written. One that raises is
  logged, and the run stays as it ended.

A declaration contradicting itself raises `ImproperlyConfigured`: a name declared twice, no `secret`, `NEVER` or
`FAILURES` beside `files` or `may_start` (a run nobody could find), `NEVER` among `log_choices`, a period outside its
own bounds.

### What is written down: `Log`

- `ALWAYS`: every run, from when it's sent.
- `WHEN_USEFUL`: a run once it ends, unless it returned `NOTHING_DONE`; one a person started, from when it's sent.
- `FAILURES`: a run once it fails.
- `NEVER`: none - code alone chooses it.

## Inside a run

```python
from isik.django.apps.tasks.runs import attach_file, progress


@declare_task("people.export", title=_("Export people"), secret=[], files=True)
def export_people(columns):
    for done, chunk in enumerate(chunks, 1):
        progress(done, len(chunks), _("Writing people"))
        ...
    attach_file(csv_text, "people.csv")
```

`progress(done, total=None, note="")` says how far the run is, and raises `Cancelled` once somebody asked it to
stop: a run stops where it says how far it is, and ends cancelled. `attach_file(content, name, keep_for=)` keeps a
file - a `File`, bytes or text - for `keep_for` (within the task's bounds, None for forever), else as long as its
starter chose, else its task's `keep_files_for`. A run that had nothing to do returns `NOTHING_DONE` -
`done_or_nothing(found)` turns counts that are all zero into it.

## Starting, cancelling, running again

```python
from isik.django.apps.tasks.starting import Refused, start, start_as_system

run = start("people.export", by=request.user, kwargs={"columns": [...]}, via="admin", impersonator=hijacker,
            keep_files_for=timedelta(days=30))
run = start_as_system("people.export", kwargs={...}, via="command")
```

`start()` holds the declaration's rules and raises `Refused` - its `code` and the requirement the person lacks
(`missing`) - where it doesn't let them. `start_as_system()` holds none. Either writes the run queued and sends the
task once the transaction commits. `keep_files_for` is how long the run's file is kept, within the task's bounds -
None for forever. `cancel(run, user)`, `run_again(run, user, via=, impersonator=)` (refused where any input is
hidden), `check_see(run, user)` and `check_download(run, user)` hold the rest, and `may_do(run, user)` says which of
"cancel", "run_again" and "download" they'd allow.

The starter is carried in the task's message, so a retry, and every task a run sends, keeps it.

## Forgetting a person

`runs.forget_person(person_id)` takes a person off every run they started or acted in, and puts in what `FORGET`
answers for its input and result. It runs for an account deleted (`account_deleted`).

## The API

```python
router.register("tasks", TaskViewSet, basename="tasks")
router.register("task-runs", TaskRunViewSet, basename="task-runs")
```

- `GET tasks/`, `GET tasks/<name>/`: the tasks a person may start, see the runs of, or configure - one nobody
  declared where `MAY_SEE` lets them, `declared: false` - each with whether they `may_start` and `may_configure`
  it, `one_at_a_time` (`"everywhere"`, `"per_person"`, argument names, or null), `takes` (each argument a start
  takes by `name`, whether it's `required` and `secret`), `log` (`effective`, `code`, `choices`), and
  `keep_runs_for` and `keep_files_for` (`effective`, `code`, `least`, `most`, `forever_allowed`).
- `PATCH tasks/<name>/`: `log`, `keep_runs_for`, `keep_files_for` - within the declaration's choices and bounds.
- `POST task-runs/` `{"task": name, "kwargs": {...}, "keep_files_for": ...}`: starts it, via `TaskRunViewSet.via`
  (`"request"`), naming who really acted as `TaskRunViewSet.impersonator(request)` answers (None unless overridden).
- `GET task-runs/`, `GET task-runs/<id>/`: their own runs, and those of tasks whose `may_see` they hold, newest
  first, through the viewset's filter backends (`filterset_fields`: task_name, state, via, person_id,
  parent_task_id). Each run says what the caller `may` do to it now, and `parent_id`, the run that sent it where
  that one was kept.
- `POST task-runs/<id>/cancel/`, `POST task-runs/<id>/run-again/`, `GET task-runs/<id>/download/`.

A task's answer has every key for a task nobody declared too, empty or null. drf-spectacular reads each answer and
body (`TaskRead`, `TaskRun`, `TaskStart`); add `enum_name_overrides()` to `ENUM_NAME_OVERRIDES` to name the enums
`TaskLogEnum` and `TaskRunActionEnum`. The PATCH, `cancel/` and `run-again/` ask no `If-Match`, with isik's own
reasons. A period is whole seconds or `"forever"`; sent as null, the declaration's. A refusal is `{"detail", "code"}`, with
`missing` where the project shows a caller what they lack (`SHOWS_MISSING_PERMISSIONS`). Every write takes an
`Idempotency-Key`.

## Cleaning up

Two scheduled tasks, neither with a schedule of isik's - `override_scheduled_task(name, every=...)`:

- `isik.tasks.clean_up` deletes finished runs past their task's `keep_runs_for`, never one kept forever, and their
  files.
- `isik.tasks.sweep` deletes files past `file_expires_at`, and calls runs unfinished past `LOST_AFTER` lost.
