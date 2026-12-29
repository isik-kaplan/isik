"""
Each scheduled task's runs, as a worker runs them - written to its row from Celery's `task_prerun` and
`task_postrun`, which the app connects. A run is a scheduled task's when its message names one (`RUN_HEADER`), as
beat and `run_now()` send it: the same Celery task sent from elsewhere is no run of it.

A run's start - before the task's body, which a partition's run enters its partition in - goes to its row in the
partition `PARTITION_HEADER` names, the deployment-wide one without: it sets the row's `last_task_id`,
`last_started_at` and clears its end. Its end writes `last_finished_at`, `last_outcome` and `last_error` - only where
`last_task_id` is still its own, so a run ending after a later one started leaves the later one's start be.
"""

from django.utils import timezone

from isik.django.apps.scheduling.swapping import get_task_state_model
from isik.django.scheduling import RUN_HEADER, Outcome, partition_of


# Celery's state at a run's end, as an outcome.
OUTCOMES = {
    "SUCCESS": Outcome.SUCCEEDED,
    "FAILURE": Outcome.FAILED,
    "RETRY": Outcome.RETRIED,
    "IGNORED": Outcome.IGNORED,
    "REJECTED": Outcome.REJECTED,
}


def scheduled_task_of(task):
    """The name of the scheduled task the Celery `task` runs as now - None for a run sent as none."""
    return (task.request.headers or {}).get(RUN_HEADER)


def started(sender, task_id, task, **kwargs):
    """A run starting - `task_prerun`'s receiver."""
    name = scheduled_task_of(task)
    if name is not None:
        get_task_state_model()._default_manager.filter(name=name, partition=partition_of(task)).update(
            last_task_id=task_id,
            last_started_at=timezone.now(),
            last_finished_at=None,
            last_outcome=None,
            last_error=None,
        )


def finished(sender, task_id, task, retval, state, **kwargs):
    """A run ending - `task_postrun`'s receiver."""
    if scheduled_task_of(task) is not None:
        get_task_state_model()._default_manager.filter(last_task_id=task_id).update(
            last_finished_at=timezone.now(),
            last_outcome=OUTCOMES[state].value,
            last_error=_error(retval),
        )


def _error(retval):
    """What a run ending on `retval` raised - its class and message - or None for a run that returned."""
    if not isinstance(retval, BaseException):
        return None
    message = str(retval)
    return f"{type(retval).__name__}: {message}" if message else type(retval).__name__
