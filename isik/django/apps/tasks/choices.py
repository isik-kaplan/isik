"""The tasks app's choices: how much of a task's runs is kept, and where a run is."""

from django.db import models

from isik._internal.translation import gettext_lazy


class Log(models.TextChoices):
    """Which of a task's runs are written down."""

    ALWAYS = "always", gettext_lazy("Every run")
    # A run that returned NOTHING_DONE leaves no row - one a person started always does.
    WHEN_USEFUL = "when_useful", gettext_lazy("Runs that did something")
    FAILURES = "failures", gettext_lazy("Failed runs")
    # Code alone sets it: staff never choose to see nothing.
    NEVER = "never", gettext_lazy("No runs")


class RunState(models.TextChoices):
    """Where a run is."""

    QUEUED = "queued", gettext_lazy("Queued")
    RUNNING = "running", gettext_lazy("Running")
    RETRYING = "retrying", gettext_lazy("Waiting to retry")
    SUCCEEDED = "succeeded", gettext_lazy("Succeeded")
    NOTHING_DONE = "nothing_done", gettext_lazy("Had nothing to do")
    FAILED = "failed", gettext_lazy("Failed")
    CANCELLED = "cancelled", gettext_lazy("Cancelled")
    # A worker that stopped mid-run, found by the sweep.
    LOST = "lost", gettext_lazy("Lost")


FINISHED = (RunState.SUCCEEDED, RunState.NOTHING_DONE, RunState.FAILED, RunState.CANCELLED, RunState.LOST)
UNFINISHED = (RunState.QUEUED, RunState.RUNNING, RunState.RETRYING)


class RunAction(models.TextChoices):
    """What a person may do to a run - as its `may` says."""

    CANCEL = "cancel", gettext_lazy("Cancel")
    RUN_AGAIN = "run_again", gettext_lazy("Run again")
    DOWNLOAD = "download", gettext_lazy("Download")
