"""
`ISIK['DJANGO']['SCHEDULING']`, the setting the scheduling app reads:

    ISIK['DJANGO']['SCHEDULING'] = {"TASKS": "billing.scheduled_tasks", "TASK_MODEL": "ops.ScheduledTaskState"}

Keys this module doesn't know are refused by a system check, `isik.E031`.
"""

from django.utils.module_loading import import_string

from isik.django.conf import django_area


# TASK_MODEL - the task state model, "app_label.Model" - is read by swapping.py: isik's, unless the project owns it.
KEYS = (
    # The module declaring the project's scheduled tasks - imported wherever the declarations are read.
    "TASKS",
    "TASK_MODEL",
    # A file the scheduler touches after each tick - its age says whether beat is alive, for a healthcheck to read.
    "HEARTBEAT",
    # f(task) -> the partitions it runs in, each a str, None for deployment-wide - by its dotted path. Unset, [None].
    "PARTITIONS",
    # f(task, deployment_row, partition_row) -> the State beat runs it as in a partition - partition_row None
    # deployment-wide. Unset, the partition's row, else the deployment's, as state.effective_state() reads it.
    "EFFECTIVE_STATE",
    # f(task, row) -> whether staff may change its state row `row` - its partition is row.partition. Unset, always.
    "WRITABLE",
)
HOOKS = ("PARTITIONS", "EFFECTIVE_STATE", "WRITABLE")


def configured():
    """`ISIK['DJANGO']['SCHEDULING']` as the project set it."""
    area = django_area("SCHEDULING")
    return area if isinstance(area, dict) else {}


def hook(name):
    """The hook `name` - imported where it's given by its dotted path - or None where it isn't set."""
    value = configured().get(name)
    return import_string(value) if isinstance(value, str) else value
