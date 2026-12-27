"""The test project's declared tasks - the tasks app's DECLARATIONS."""

from datetime import timedelta

from isik.django.apps.tasks.choices import Log
from isik.django.apps.tasks.declarations import NOTHING_DONE, PER_PERSON, adopt_task, declare_task
from isik.django.apps.tasks.runs import attach_file, progress
from isik.django.permissions import any_of


EXPORT = "testapp:export:people"
SEE = "testapp:see:runs"
CONFIGURE = "testapp:configure:tasks"
CALLED = []


@declare_task(
    "testapp.export_people",
    title="Export people",
    description="Writes everyone out.",
    secret=["token"],
    may_start=EXPORT,
    may_see=SEE,
    may_cancel=SEE,
    may_configure=CONFIGURE,
    files=True,
    keep_files_for=timedelta(days=7),
    keep_files_for_bounds=(timedelta(days=1), timedelta(days=30)),
    keep_runs_for=timedelta(days=90),
    one_at_a_time=PER_PERSON,
    on_done=lambda run: CALLED.append(("done", run.task_id)),
    on_failed=lambda run: CALLED.append(("failed", run.task_id)),
)
def export_people(columns, token=None, fail=False, nothing=False):
    progress(1, 2, "writing")
    if fail:
        raise ValueError("no people")
    if nothing:
        return NOTHING_DONE
    attach_file("name\nalice\n", "people.csv")
    return {"columns": columns}


@declare_task("testapp.tidy", title="Tidy", secret=[], log=Log.WHEN_USEFUL, may_start=any_of(EXPORT, SEE))
def tidy(found=0):
    return found or NOTHING_DONE


@declare_task("testapp.ping", title="Ping", secret=[], log=Log.FAILURES)
def ping(fail=False):
    if fail:
        raise RuntimeError("down")
    return "pong"


@declare_task("testapp.quiet", title="Quiet", secret=[], log=Log.NEVER, keep_run_forever=True)
def quiet():
    return "shh"


adopt_task("isik.tasks.clean_up", title="Clean up task runs", secret=[], log=Log.WHEN_USEFUL, locked=True)
adopt_task("isik.tasks.sweep", title="Sweep task runs", secret=[], log=Log.WHEN_USEFUL)
