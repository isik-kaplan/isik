"""
The project's two models of the tasks app, subclassed from these and named in `ISIK['DJANGO']['TASKS']`:

    class Task(AbstractTask):
        class Meta(AbstractTask.Meta):
            db_table = "task"

    class TaskRun(AbstractTaskRun):
        class Meta(AbstractTaskRun.Meta):
            db_table = "task_run"

`AbstractTask` is a declared task's row - written after each migrate - holding what staff changed. `AbstractTaskRun`
is one run. The database holds a run's rules: once finished, only who started it, its input, result and file may
change - each to forget or sweep something - and only the clean-up deletes runs, never one kept forever.
"""

import pgtrigger
from django.core.files.storage import storages
from django.db import models
from django.db.models.signals import class_prepared

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.models import BaseModel
from isik.django.apps.common.db.triggers import ProtectTruncate
from isik.django.apps.tasks import conf
from isik.django.apps.tasks.choices import FINISHED, Log, RunState


def run_storage():
    """The storage STORAGE names - read when a file is, so a project's setting holds without a migration."""
    return storages[conf.setting("STORAGE")]


def run_file_path(run, filename):
    return f"tasks/{run.task_name}/{run.pk}/{filename}"


class AbstractTask(BaseModel):
    """A task that runs: one row per name, written after each migrate; staff's choices of how it's kept."""

    name = models.CharField(
        max_length=200,
        unique=True,
        help_text=gettext_lazy("The task's Celery name."),
        db_comment="The task's Celery name - one row per task, declared or seen run.",
        verbose_name=gettext_lazy("name"),
    )
    title = models.CharField(
        max_length=200,
        blank=True,
        help_text=gettext_lazy("What staff see it as."),
        db_comment="Its declared title, written after each migrate - empty for a task nobody declared.",
        verbose_name=gettext_lazy("title"),
    )
    declared = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether the project declares it."),
        db_comment="Whether a declaration names it - false for one written when it was first seen run.",
        verbose_name=gettext_lazy("declared"),
    )
    retired_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its declaration went away."),
        db_comment="When a migrate found its declaration gone - null while it's declared. Its runs stay.",
        verbose_name=gettext_lazy("retired at"),
    )
    log = models.CharField(
        max_length=16,
        null=True,
        blank=True,
        choices=Log.choices,
        help_text=gettext_lazy("Which runs are kept, as staff chose - none for the declaration's."),
        db_comment="The Log staff chose within the declaration's log_choices - null for the declaration's. Never "
        "never: only code keeps no runs.",
        verbose_name=gettext_lazy("log"),
    )
    keep_runs_for = models.DurationField(
        null=True,
        blank=True,
        help_text=gettext_lazy("How long finished runs are kept, as staff chose - none for the declaration's."),
        db_comment="How long the clean-up keeps a finished run, as staff chose within the declaration's bounds - "
        "null for the declaration's.",
        verbose_name=gettext_lazy("keep runs for"),
    )
    keep_files_for = models.DurationField(
        null=True,
        blank=True,
        help_text=gettext_lazy("How long a run's file is kept, as staff chose - none for the declaration's."),
        db_comment="How long a run's file is kept, as staff chose within the declaration's bounds - null for the "
        "declaration's.",
        verbose_name=gettext_lazy("keep files for"),
    )

    keep_runs_forever = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether finished runs are kept forever, as staff chose."),
        db_comment="Whether staff chose to keep finished runs forever, where the declaration's bounds allow it - "
        "keep_runs_for is null then.",
        verbose_name=gettext_lazy("keep runs forever"),
    )
    keep_files_forever = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether a run's file is kept forever, as staff chose."),
        db_comment="Whether staff chose to keep a run's file forever, where the declaration's bounds allow it - "
        "keep_files_for is null then.",
        verbose_name=gettext_lazy("keep files forever"),
    )

    def __str__(self):
        return self.name

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(log=Log.NEVER),
                name="%(app_label)s_%(class)s_log_never_from_code",
                violation_error_message=gettext_lazy("Only code keeps no runs of a task."),
            ),
            models.CheckConstraint(
                condition=models.Q(keep_runs_forever=False) | models.Q(keep_runs_for__isnull=True),
                name="%(app_label)s_%(class)s_runs_forever_or_for",
                violation_error_message=gettext_lazy("Runs are kept forever or for a time, not both."),
            ),
            models.CheckConstraint(
                condition=models.Q(keep_files_forever=False) | models.Q(keep_files_for__isnull=True),
                name="%(app_label)s_%(class)s_files_forever_or_for",
                violation_error_message=gettext_lazy("Files are kept forever or for a time, not both."),
            ),
        ]


class AbstractTaskRun(BaseModel):
    """One run of a task: who started it and how, its input, where it is, and what it came to."""

    # What a finished run may still change: who started it and what it held, to forget a person, and its file,
    # which the sweep deletes - and the row's own timestamp.
    FORGETTABLE_FIELDS = (
        "person_id",
        "person_name",
        "impersonator_id",
        "impersonator_name",
        "input",
        "result",
        "file",
        "file_expires_at",
        "updated_at",
    )

    task_name = models.CharField(
        max_length=200,
        db_index=True,
        help_text=gettext_lazy("The task's Celery name."),
        db_comment="The Celery name of the task run - its task row's name.",
        verbose_name=gettext_lazy("task"),
    )
    task_id = models.CharField(
        max_length=255,
        unique=True,
        help_text=gettext_lazy("Celery's id of the run."),
        db_comment="Celery's task id - a retry keeps it, and keeps this row.",
        verbose_name=gettext_lazy("task id"),
    )
    parent_task_id = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("The run that sent it, where one did."),
        db_comment="Celery's id of the run that sent this one - null for one sent from outside a task.",
        verbose_name=gettext_lazy("parent task id"),
    )
    partition = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("The partition it was sent in."),
        db_comment="The partition the task was sent in, as PARTITION answered - null for none.",
        verbose_name=gettext_lazy("partition"),
    )
    state = models.CharField(
        max_length=16,
        choices=RunState.choices,
        default=RunState.QUEUED,
        db_index=True,
        help_text=gettext_lazy("Where it is."),
        db_comment="Where the run is: queued, running, retrying, or finished - succeeded, nothing_done, failed, "
        "cancelled or lost.",
        verbose_name=gettext_lazy("state"),
    )
    via = models.CharField(
        max_length=64,
        help_text=gettext_lazy("What it was started from."),
        db_comment="What started it: isik's schedule, task, request or code, or a value of the project's naming.",
        verbose_name=gettext_lazy("via"),
    )
    schedule = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text=gettext_lazy("The scheduled task that sent it."),
        db_comment="The scheduled task beat sent it as - null for a run sent otherwise.",
        verbose_name=gettext_lazy("schedule"),
    )
    person_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("Who started it."),
        db_comment="The pk of the person who started it, a value taken when it was sent - null for nobody, or once "
        "they're forgotten.",
        verbose_name=gettext_lazy("person id"),
    )
    person_name = models.CharField(
        max_length=255,
        blank=True,
        help_text=gettext_lazy("Their name then."),
        db_comment="The name of the person who started it, as it was then - empty once they're forgotten.",
        verbose_name=gettext_lazy("person name"),
    )
    impersonator_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("Who acted as them, where somebody did."),
        db_comment="The pk of who acted as person_id when it was started - null where nobody did.",
        verbose_name=gettext_lazy("impersonator id"),
    )
    impersonator_name = models.CharField(
        max_length=255,
        blank=True,
        help_text=gettext_lazy("Their name then."),
        db_comment="The name of who acted as the person, as it was then.",
        verbose_name=gettext_lazy("impersonator name"),
    )
    input = models.JSONField(
        null=True,
        blank=True,
        help_text=gettext_lazy("What it was given, its secrets hidden."),
        db_comment="Its arguments by name, those declared secret hidden - null where all of it is hidden.",
        verbose_name=gettext_lazy("input"),
    )
    input_hidden = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether its whole input is hidden."),
        db_comment="Whether its input was never stored - a task nobody declared.",
        verbose_name=gettext_lazy("input hidden"),
    )
    result = models.JSONField(
        null=True,
        blank=True,
        help_text=gettext_lazy("What it returned."),
        db_comment="What it returned, as JSON or its text.",
        verbose_name=gettext_lazy("result"),
    )
    error = models.TextField(
        blank=True,
        help_text=gettext_lazy("What it raised."),
        db_comment="The class and message of what its last attempt raised.",
        verbose_name=gettext_lazy("error"),
    )
    attempts = models.PositiveIntegerField(
        default=0,
        help_text=gettext_lazy("How many times a worker started it."),
        db_comment="How many times a worker started it - a retry adds one.",
        verbose_name=gettext_lazy("attempts"),
    )
    progress_done = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=gettext_lazy("How much it has done."),
        db_comment="How much of its work it said it has done - null until it says.",
        verbose_name=gettext_lazy("progress done"),
    )
    progress_total = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=gettext_lazy("How much there is to do."),
        db_comment="How much work it said there is - null where it doesn't know.",
        verbose_name=gettext_lazy("progress total"),
    )
    progress_note = models.CharField(
        max_length=255,
        blank=True,
        help_text=gettext_lazy("What it's doing."),
        db_comment="What it said it's doing now.",
        verbose_name=gettext_lazy("progress note"),
    )
    cancel_asked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When somebody asked it to stop."),
        db_comment="When a cancel was asked - a running run stops at its next progress().",
        verbose_name=gettext_lazy("cancel asked at"),
    )
    file = models.FileField(
        storage=run_storage,
        upload_to=run_file_path,
        max_length=500,
        null=True,
        blank=True,
        help_text=gettext_lazy("The file it made."),
        db_comment="The file the run kept, in STORAGE - null once the sweep deletes it.",
        verbose_name=gettext_lazy("file"),
    )
    file_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When its file is deleted."),
        db_comment="When the sweep deletes its file - null for kept forever, or no file.",
        verbose_name=gettext_lazy("file expires at"),
    )
    keep_file_for = models.DurationField(
        null=True,
        blank=True,
        help_text=gettext_lazy("How long its file is kept, as its starter chose - none for its task's."),
        db_comment="How long its file is kept, as its starter chose within its task's bounds - null for its "
        "task's, or forever.",
        verbose_name=gettext_lazy("keep file for"),
    )
    keep_file_forever = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether its starter chose to keep its file forever."),
        db_comment="Whether its starter chose to keep its file forever, where its task's bounds allow it - "
        "keep_file_for is null then.",
        verbose_name=gettext_lazy("keep file forever"),
    )
    keep_forever = models.BooleanField(
        default=False,
        help_text=gettext_lazy("Whether it's never deleted."),
        db_comment="Its task's keep_run_forever when it was written - such a run is never deleted.",
        verbose_name=gettext_lazy("keep forever"),
    )
    queued_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When it was sent."),
        db_comment="When it was sent - null for a run written only once a worker had it.",
        verbose_name=gettext_lazy("queued at"),
    )
    started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=gettext_lazy("When a worker last started it."),
        db_comment="When a worker started its latest attempt.",
        verbose_name=gettext_lazy("started at"),
    )
    finished_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("When it ended."),
        db_comment="When it ended - null while it's unfinished. Once set, the run is locked but for forgetting.",
        verbose_name=gettext_lazy("finished at"),
    )

    def __str__(self):
        return f"{self.task_name} {self.task_id}"

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=models.Q(finished_at__isnull=True, state__in=[s.value for s in RunState if s not in FINISHED])
                | models.Q(finished_at__isnull=False, state__in=[s.value for s in FINISHED]),
                name="%(app_label)s_%(class)s_finished_when_finished",
                violation_error_message=gettext_lazy("A run has an end exactly when it's finished."),
            ),
            models.CheckConstraint(
                condition=models.Q(keep_file_forever=False) | models.Q(keep_file_for__isnull=True),
                name="%(app_label)s_%(class)s_file_forever_or_for",
                violation_error_message=gettext_lazy("A file is kept forever or for a time, not both."),
            ),
        ]


def locked_columns(model):
    """The columns of `model`, a run model, that a finished run never changes."""
    forgettable = set(model.FORGETTABLE_FIELDS)
    return [field.column for field in model._meta.concrete_fields if field.name not in forgettable]


def _rules(sender, **kwargs):
    if sender._meta.abstract or sender._meta.proxy or not issubclass(sender, AbstractTaskRun):
        return
    changed = " OR ".join(f'OLD."{column}" IS DISTINCT FROM NEW."{column}"' for column in locked_columns(sender))
    for trigger in (
        # Only the clean-up deletes runs, past this trigger (`pgtrigger.ignore`) - never one kept forever.
        pgtrigger.Protect(name="protect_run_delete", operation=pgtrigger.Delete),
        pgtrigger.Protect(
            name="protect_kept_run_delete", operation=pgtrigger.Delete, condition=pgtrigger.Q(old__keep_forever=True)
        ),
        ProtectTruncate(name="protect_run_truncate"),
        pgtrigger.Protect(
            name="protect_finished_run",
            operation=pgtrigger.Update,
            condition=pgtrigger.Condition(f'OLD."finished_at" IS NOT NULL AND ({changed})'),
        ),
    ):
        pgtrigger.register(trigger)(sender)


class_prepared.connect(_rules, dispatch_uid="isik_tasks_run_rules")
