"""
The task state model's abstract base - `AbstractScheduledTaskState` - for a project to own the table: subclass it,
track its history - leaving out its bookkeeping fields, which each run writes - and name it in
`ISIK['DJANGO']['SCHEDULING']['TASK_MODEL']`.

    @track_events(exclude=AbstractScheduledTaskState.BOOKKEEPING_FIELDS)
    class ScheduledTaskState(AbstractScheduledTaskState):
        class Meta(AbstractScheduledTaskState.Meta):
            db_table = "scheduled_task_state"
"""

from django.db import models

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.models import BaseModel
from isik.django.scheduling import Outcome, Source


class AbstractScheduledTaskState(BaseModel):
    """
    What staff did to one declared scheduled task - deployment-wide, or in one partition: whether it's paused, the
    schedule they gave it, and the restart mode they chose - each kept, or set back to the declaration's at a
    scheduler start, as its `on_restart` says - and when beat last sent it, which a scheduler start reads back - and
    its last run, as the worker ran it. Those are bookkeeping fields: writing them moves neither the row's ETag nor
    its history.
    """

    BOOKKEEPING_FIELDS = (
        "last_run_at",
        "last_task_id",
        "last_started_at",
        "last_finished_at",
        "last_outcome",
        "last_error",
    )

    name = models.CharField(
        max_length=200,
        help_text=gettext_lazy("The scheduled task's declared name."),
        db_comment="The declared scheduled task this row is the state of - one row per name and partition.",
        verbose_name=gettext_lazy("name"),
    )
    partition = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text=gettext_lazy("The partition the task runs in as this row says - none deployment-wide."),
        db_comment="The partition, as SCHEDULING's PARTITIONS hook names it, this row is the task's state in. Null "
        "for the deployment-wide row.",
        verbose_name=gettext_lazy("partition"),
    )
    paused = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether the task is paused."),
        db_comment="Whether the scheduler leaves the task unrun - seeded from its declaration.",
        verbose_name=gettext_lazy("paused"),
    )
    every = models.DurationField(
        null=True,
        blank=True,
        help_text=gettext_lazy("How often staff have it run - none for the declaration's schedule."),
        db_comment="The interval staff gave the task. Null, with crontab null, for its declared schedule.",
        verbose_name=gettext_lazy("every"),
    )
    crontab = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text=gettext_lazy("The crontab staff have it run at - none for the declaration's schedule."),
        db_comment="The crontab staff gave the task, five fields. Null, with every null, for its declared schedule.",
        verbose_name=gettext_lazy("crontab"),
    )
    on_restart = models.CharField(
        max_length=16,
        null=True,
        blank=True,
        choices=[(source.value, source.value) for source in Source],
        help_text=gettext_lazy("The restart mode staff chose - none for the declaration's."),
        db_comment="code or database, as staff chose it where the declaration lets them; null for the declaration's.",
        verbose_name=gettext_lazy("on restart"),
    )
    run_by_hand_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When staff last ran it by hand."),
        db_comment="When staff last asked for the task to run now - its history says who.",
        verbose_name=gettext_lazy("run by hand at"),
    )
    last_run_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When beat last sent it on its schedule."),
        db_comment="When beat last sent the task on its schedule - read back at a scheduler start, so a restart "
        "keeps its clock. Writing it isn't a change to the row: updated_at and the history stay put.",
        verbose_name=gettext_lazy("last run at"),
    )
    last_task_id = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text=gettext_lazy("The Celery task id of its last run."),
        db_comment="The Celery task id of the run last started - only that run's end is written over it, so an "
        "earlier run ending late leaves it be.",
        verbose_name=gettext_lazy("last task id"),
    )
    last_started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When a worker last started it."),
        db_comment="When a worker started the task's last run - on its schedule or by hand.",
        verbose_name=gettext_lazy("last started at"),
    )
    last_finished_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its last run ended - none while it runs."),
        db_comment="When the task's last run ended. Null while it runs, and after a worker died running it.",
        verbose_name=gettext_lazy("last finished at"),
    )
    last_outcome = models.CharField(
        max_length=16,
        null=True,
        blank=True,
        choices=[(outcome.value, outcome.value) for outcome in Outcome],
        help_text=gettext_lazy("How its last run ended - none while it runs."),
        db_comment="succeeded, failed, retried, ignored or rejected - Celery's state at the run's end. Null while "
        "it runs.",
        verbose_name=gettext_lazy("last outcome"),
    )
    last_error = models.TextField(
        null=True,
        blank=True,
        help_text=gettext_lazy("What its last run raised."),
        db_comment="The exception the task's last run ended on, as its class and message. Null for a run that "
        "raised none.",
        verbose_name=gettext_lazy("last error"),
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["name", "partition"],
                nulls_distinct=False,
                name="%(app_label)s_%(class)s_one_per_partition",
                violation_error_message=gettext_lazy("A task has one row per partition, and one deployment-wide."),
            ),
            models.CheckConstraint(
                condition=models.Q(every__isnull=True) | models.Q(crontab__isnull=True),
                name="%(app_label)s_%(class)s_one_schedule",
                violation_error_message=gettext_lazy("A task runs every so often or at a crontab, not both."),
            ),
        ]
