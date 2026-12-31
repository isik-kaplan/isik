# scheduling

A scheduled task is declared once, in code: the Celery task it sends, its schedule, and what staff may do to it.
isik declares its own apps' tasks; a project declares its own and changes isik's.

- `isik.django.scheduling` - the declarations, and `merge_beat_schedule()` putting them in a Celery app's beat. It
  needs no database and imports no Django as it's imported, so a project's `celery.py` uses it before Django is set up.
- `isik.django.apps.scheduling` (`isik[scheduling]`) - staff controls: each task's state in a row of the project's
  own model, isik's beat scheduler running the tasks as declarations and rows say, and a REST API letting staff do to
  each what its declaration allows.

## Declaring

```python
# celery.py
from datetime import timedelta

from django.utils.translation import gettext_lazy as _

from isik.django.scheduling import StaffMay, Source, merge_beat_schedule, override_scheduled_task, scheduled_task

app = Celery("project")
app.config_from_object("django.conf:settings", namespace="CELERY")

scheduled_task(
    "billing.renew",
    task="billing.tasks.renew",            # the Celery task it sends
    crontab="0 3 * * *",                   # or every=timedelta(...)
    title=_("Renew subscriptions"),        # what staff see it as - a string, or gettext_lazy's
    description=_("Charges each subscription due today and extends it a month."),
    kwargs={"grace": 3},                   # args=, kwargs=, options= - apply_async()'s
    staff_may=StaffMay.VIEW | StaffMay.PAUSE | StaffMay.RUN_NOW,
    on_restart=Source.CODE,                # the default
    source_editable=False,                 # the default
)
override_scheduled_task("isik.accounts.sweep_deletions", every=timedelta(hours=1))
merge_beat_schedule(app)
```

`ISIK["DJANGO"]["SCHEDULING"]["TASKS"]` may name a module declaring them instead - one importing no models - which isik
imports wherever the declarations are read.

- `staff_may` - what staff may do through the API: `VIEW`, `PAUSE` (and resume), `RUN_NOW`, `RESCHEDULE`. `VIEW |
  PAUSE` unless given.
- `on_restart` - what a task is after the scheduler starts: `Source.CODE`, its declared schedule and pause again;
  `Source.DATABASE`, what staff saved, the declaration seeding it once.
- `source_editable` - whether staff may switch `on_restart` themselves. False: the declaration's always rules.
- `paused` - whether it starts paused.
- `title` and `description` - what staff see it as: a short name, and a sentence saying what it does. Each is a
  string or a lazy translation (`gettext_lazy`, imported as `_` above), translated where it's shown. None unless
  given.

`override_scheduled_task(name, **changes)` changes any declared task - isik's own included - as `scheduled_task()`
takes it; a schedule given replaces the other kind. A project rewords isik's tasks the same way:
`override_scheduled_task("isik.features.sweep", title=_("Feature changes"), description=_("..."))`.

isik's own, declared for each of its apps installed - each with a title and a description, translated with isik's
catalog:

| task | schedule | title |
|---|---|---|
| `isik.notifications.fan_out` | every 10 seconds | Send waiting notifications |
| `isik.notifications.reap_stranded` | every minute | Recover stranded deliveries |
| `isik.notifications.prune_attempts` | every hour | Prune delivery attempts |
| `isik.notifications.prune_notices` | every hour | Prune sent notices |
| `isik.features.sweep` | every minute | Apply grants starting or ending |
| `isik.accounts.sweep_deletions` | none - the project gives it one | Delete accounts due for deletion |
| `isik.inbound.work` | none - the project gives it one | Process inbound webhooks |

### Requiring titles and descriptions

`Check.SCHEDULED_TASK_DESCRIPTIONS` (`isik.E033`, the scheduling app's) refuses a declared task without a title or a
description, naming it. It's off unless a project turns it on - one showing its tasks to staff:

```python
ISIK = {"DJANGO": {"CHECKS": {Check.SCHEDULED_TASK_DESCRIPTIONS: {CheckOption.ENABLED: True}}}}
```

isik's own tasks pass it as they are.

`merge_beat_schedule(app)` merges every declared task with a schedule into the app's beat schedule once it's
configured, the app's own entries kept beside them. A task with no schedule isn't merged - give it one.

## Staff controls

```python
INSTALLED_APPS = [..., "isik.django.apps.scheduling"]
CELERY_BEAT_SCHEDULER = "isik.django.apps.scheduling.scheduler:Scheduler"

router.register("scheduled-tasks", ScheduledTaskViewSet, basename="scheduled-task")   # isik.django.apps.scheduling.drf
```

With isik's scheduler the declarations are beat's schedule - `merge_beat_schedule()` merges nothing, and a beat
schedule of the Celery app's own beside it is refused at its start, as is a declaration naming a Celery task that
doesn't exist. Each task's row says what staff did to it: `paused`, the schedule they gave it (`every` or
`crontab`, both null for the declaration's), the restart mode they chose (`on_restart`, null for the
declaration's), and when they last ran it by hand. The scheduler reads the rows again every
`beat_max_loop_interval` (Celery's `CELERY_BEAT_MAX_LOOP_INTERVAL`), so what staff change reaches beat within it -
the project sets how soon.

Beat writes each task's last run to its row (`last_run_at`) as it sends it, and a scheduler start reads it back, so
a restart keeps every task's clock: an interval task runs an interval after its last run, not after the restart,
and one that came due while beat was down runs once at the start.

Each worker writes the runs of the scheduled tasks it runs to their rows: `last_started_at` as a run starts, then
`last_finished_at`, `last_outcome` - `succeeded`, `failed`, `retried`, `ignored` or `rejected`, Celery's state at
its end - and `last_error`, the exception it ended on as its class and message. A run is a scheduled task's when
its message names it - the header `isik_scheduled_task` (`RUN_HEADER`), which beat and `run/` send it with - so
the same Celery task sent from anywhere else is no run of it. A start clears the last run's end, and an end is
written only over its own start (`last_task_id`, the Celery task id): a slow run ending after the next one
started leaves the next one's start be. A run whose worker died never ends - its row says it started, and no end.

A project's subclass of `Scheduler` is isik's scheduler too: `CELERY_BEAT_SCHEDULER` naming it, by path or as the
class, merges nothing either.

### Beat's heartbeat

With `ISIK['DJANGO']['SCHEDULING']['HEARTBEAT']` set to a path, the scheduler touches that file after each tick.
Beat ticks at least every `beat_max_loop_interval` (Celery's default is 300 seconds), so a file older than a few of
them is a beat that's stuck or gone. A container's healthcheck reads it with no Django to start - here against the
default, allowing two intervals and a minute:

```yaml
healthcheck:
  test: ["CMD-SHELL", "find /tmp/beat-heartbeat -mmin -11 | grep -q ."]
```

### Partitions

A task can run once per partition - per tenant, say - each with a row of its own: `partition` names it, null for the
deployment-wide row, one row per task and partition (a unique constraint with `nulls_distinct=False`, Postgres 15 or
newer). Three hooks in `ISIK['DJANGO']['SCHEDULING']`, each a callable or its dotted path, say how:

```python
ISIK["DJANGO"]["SCHEDULING"] = {
    "PARTITIONS": "ops.scheduling.partitions",            # f(task) -> ["acme", "globex", None]
    "EFFECTIVE_STATE": "ops.scheduling.effective",        # f(task, deployment_row, partition_row) -> State
    "WRITABLE": "ops.scheduling.writable",                # f(task, row) -> bool
}
```

- `PARTITIONS` - the partitions `task` runs in, None among them for deployment-wide. Unset, `[None]`: deployment-wide
  alone. The scheduler asks it at each read, so a partition come or gone reaches beat within
  `beat_max_loop_interval`. A partition without its row gets one as it's read, seeded from the declaration - an
  insert only where a row is missing, so a read finding every row writes nothing. A partition it no longer names
  drops out of beat; its rows stay, running nothing, until `forget_partition(partition)`
  (`isik.django.apps.scheduling.state`) deletes them.
- `EFFECTIVE_STATE` - the `State` (`every`, `crontab`, `paused`, `on_restart`) beat runs `task` as in a partition:
  `partition_row` is None for the deployment-wide entry. Unset, the partition's row: its pause and restart mode, and
  its schedule - where it gives none, the deployment row's, else the declaration's, so a schedule given
  deployment-wide reaches every partition that hasn't one of its own. A project's own rule - a deployment row forcing every partition, a ceiling on how often - is this
  hook.
- `WRITABLE` - whether staff may change `task`'s state row `row`, whose `partition` is None for the deployment's.
  Unset, always. The state functions ask it after the declaration, of the row locked for the change, and refuse with
  `NotAllowed` - the API's 403 - a row the refused change created gone with it. The API's `writable` is its answer
  for the row listed.

`scheduled_task(..., scope=...)` carries anything the hooks read - isik never does.

Each partition's run is sent with the header `isik_scheduled_partition` (`PARTITION_HEADER`) beside
`isik_scheduled_task`; a deployment-wide run has none. `partition_of(celery_task)` (`isik.django.scheduling`) reads
it, for a project's task base to enter the partition before the body runs. The run is written to that partition's
row - its start before the body, so a run failing to enter its partition is recorded there as failed. Its last run
is kept per partition.

`pause`, `resume`, `run_now`, `reschedule`, `set_on_restart`, `reset` and `reset_at_restart` take `partition=`, the
deployment-wide row unless given. `reconcile()` gives each task its deployment-wide row, and at a start sets a `CODE`
row back to the declaration's - a partition's too. A partition's history is its row's: the column is in it.

`last_run_at` and the run fields are bookkeeping fields of the row (`BOOKKEEPING_FIELDS`, see
[models](../common/db/models.md#bookkeeping-fields)) - writing them moves neither the row's `ETag` nor its
history.

`migrate`, and each scheduler start, reconcile the rows: every declared task gets its row, seeded from its
declaration, and a restart mode staff chose where the code no longer lets them (`source_editable` turned off) is
set back to the declaration's. At a scheduler start, a task in `CODE` mode gets its declared schedule and pause
back. Each change is logged at WARNING, and the rows' history records it under the context reason
`isik.scheduling.reconciled`.

`manage.py scheduled_tasks` lists each task as the scheduler runs it, what staff may do to it and its title, and names the
rows of tasks no longer declared; `--prune` deletes those.

## The API

`ScheduledTaskViewSet`, staff only - DRF's `IsAdminUser` unless the project sets its own `permission_classes`:

| request | needs |
|---|---|
| `GET scheduled-tasks/`, `GET scheduled-tasks/{name}/` | `VIEW` - a task without it isn't listed |
| `POST {name}/pause/`, `POST {name}/resume/` | `PAUSE` |
| `POST {name}/run/` | `RUN_NOW` - sends the task now, as beat sends it |
| `PATCH {name}/` `{"every": seconds}` or `{"crontab": "m h dom mon dow"}` | `RESCHEDULE` |
| `PATCH {name}/` `{"on_restart": "code" \| "database"}` | `source_editable` |
| `POST {name}/reset/` | `PAUSE` or `RESCHEDULE` - the declared schedule and pause back now, as far as staff may change them |
| `POST {name}/reset-at-restart/` | `source_editable` - `on_restart` back to `code`, so the next start sets it back |

A `PATCH` asks `If-Match` the task's `ETag`; every write honors an `Idempotency-Key`. Something a task's
declaration doesn't allow is a 403, `not_allowed_by_declaration`, naming what it does allow.

Each task answers with:

```json
{
  "name": "billing.renew",
  "partition": null,
  "title": "Renew subscriptions",
  "description": "Charges each subscription due today and extends it a month.",
  "task": "billing.tasks.renew",
  "code": {"every": null, "crontab": "0 3 * * *", "paused": false, "on_restart": "code"},
  "saved": {"every": 3600, "crontab": null, "paused": false, "on_restart": null},
  "effective": {"every": 3600, "crontab": null, "paused": false, "on_restart": "code"},
  "may": ["view", "pause", "run_now"],
  "writable": true,
  "run_by_hand_at": null,
  "last_run_at": "2026-11-25T03:00:00.004Z",
  "last_started_at": "2026-11-25T03:00:00.210Z",
  "last_finished_at": "2026-11-25T03:00:01.418Z",
  "last_outcome": "failed",
  "last_error": "ConnectionError: payment provider unreachable"
}
```

`code` is what `reset/` sets back; `effective` is what the scheduler runs there, as `EFFECTIVE_STATE` says;
`writable` is `WRITABLE`'s answer for its partition. `last_finished_at` and `last_outcome`
are null while the last run runs. `may` lists `switch_on_restart` for a
task whose declaration says `source_editable`.

The viewset serves one partition's rows - `scheduling_partition()`'s, None (the deployment-wide ones) unless a
subclass returns its own. A partition's API overrides it, and lists the tasks `PARTITIONS` runs there, a row added
for each one missing:

```python
class OrganizationTaskViewSet(ScheduledTaskViewSet):
    def scheduling_partition(self):
        return self.request.tenant.schema_name
```

## Owning the model

```python
@track_events(exclude=AbstractScheduledTaskState.BOOKKEEPING_FIELDS)
class ScheduledTaskState(AbstractScheduledTaskState):       # isik.django.apps.scheduling.bases
    class Meta(AbstractScheduledTaskState.Meta):
        db_table = "scheduled_task_state"

ISIK = {"DJANGO": {"SCHEDULING": {"TASK_MODEL": "ops.ScheduledTaskState"}}}
```

Its history is what says who paused, rescheduled or ran a task - `isik.E031` asks for it, leaving out its
bookkeeping fields, which each run writes.
