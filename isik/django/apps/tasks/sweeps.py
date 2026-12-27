"""
The tasks app's upkeep, each a scheduled task with no schedule of isik's - it runs once the project gives it one:

- `clean_up()` (`isik.tasks.clean_up`) deletes finished runs past their task's `keep_runs_for` - never one kept
  forever - and their files.
- `sweep()` (`isik.tasks.sweep`) deletes files past `file_expires_at`, and calls a run unchanged and unfinished for
  longer than `LOST_AFTER` lost.
"""

import pgtrigger
from django.utils import timezone

from isik.django.apps.tasks import conf
from isik.django.apps.tasks.choices import FINISHED, UNFINISHED, RunState
from isik.django.apps.tasks.runs import effective_period
from isik.django.apps.tasks.swapping import get_run_model, get_task_model


def clean_up(now=None):
    """Returns {"runs": deleted}."""
    now = now or timezone.now()
    runs = get_run_model()._default_manager
    deleted = 0
    for task in get_task_model()._default_manager.all():
        keep = effective_period(task.name, "keep_runs_for", task)
        if keep is None:
            continue
        due = runs.filter(task_name=task.name, state__in=FINISHED, finished_at__lte=now - keep, keep_forever=False)
        for run in due.exclude(file=""):
            run.file.delete(save=False)
        with pgtrigger.ignore(f"{get_run_model()._meta.label}:protect_run_delete"):
            deleted += due.delete()[0]
    return {"runs": deleted}


def sweep(now=None):
    """Returns {"files": deleted, "lost": found}."""
    now = now or timezone.now()
    runs = get_run_model()._default_manager
    files = 0
    for run in runs.filter(file_expires_at__lte=now).exclude(file=""):
        run.file.delete(save=False)
        run.file_expires_at = None
        run.save(update_fields=["file", "file_expires_at", "updated_at"])
        files += 1
    lost = 0
    lost_after = conf.setting("LOST_AFTER")
    if lost_after is not None:
        lost = runs.filter(state__in=UNFINISHED, updated_at__lte=now - lost_after).update(
            state=RunState.LOST, finished_at=now
        )
    return {"files": files, "lost": lost}
