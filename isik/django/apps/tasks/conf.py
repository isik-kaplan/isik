"""
`ISIK['DJANGO']['TASKS']`, the setting the tasks app reads:

    ISIK['DJANGO']['TASKS'] = {
        "TASK_MODEL": "jobs.Task",
        "RUN_MODEL": "jobs.TaskRun",
        "DECLARATIONS": "jobs.declared",
        "UNDECLARED": Log.WHEN_USEFUL,
        "STORAGE": "private",
    }

TASK_MODEL, RUN_MODEL and UNDECLARED are required while the app is installed. A hook is a callable or its dotted
path. Keys this module doesn't know are refused by a system check, `isik.E038`.
"""

from django.utils.module_loading import import_string

from isik.django.conf import django_area


AREA = "ISIK['DJANGO']['TASKS']"
KEYS = (
    # The project's task model and run model, "app_label.Model" - read by swapping.py.
    "TASK_MODEL",
    "RUN_MODEL",
    # The module declaring the project's tasks with declare_task() and adopt_task(); imported when it's ready.
    "DECLARATIONS",
    # The Log of a task nobody declared - a library's, isik's own: its runs written down with their input hidden.
    "UNDECLARED",
    # The storage alias a run's file is written to - a private one.
    "STORAGE",
    # f(context) -> Starter: who and how, from the history context open where a task is sent (`starters.py`).
    "STARTER",
    # f() -> the partition a task is sent in, kept on its run; None for none.
    "PARTITION",
    # How long a run may go unfinished before the sweep calls it lost - a timedelta; None, never.
    "LOST_AFTER",
    # f(run, person_id) -> {"input": ..., "result": ...}: what a run a forgotten person started holds instead.
    "FORGET",
    # What lets a person see, cancel, or configure the runs of a task whose declaration names nothing for it - a
    # permission's name, a list of them, or all_of/any_of. MAY_SEE and MAY_CANCEL cover undeclared tasks too.
    "MAY_SEE",
    "MAY_CANCEL",
    "MAY_CONFIGURE",
    # f(run, user) -> bool: asked once a person may cancel a run by MAY_CANCEL or their own start - of a superuser
    # and the run's starter too.
    "MAY_CANCEL_IF",
)
REQUIRED = ("TASK_MODEL", "RUN_MODEL", "UNDECLARED")
HOOKS = ("STARTER", "PARTITION", "FORGET", "MAY_CANCEL_IF")
DEFAULTS = {"STARTER": "isik.django.apps.tasks.starters.starter_of_context"}


def configured():
    """`ISIK['DJANGO']['TASKS']` as the project set it."""
    area = django_area("TASKS")
    return area if isinstance(area, dict) else {}


def setting(name):
    """`name`'s value: the project's, else its default, else None - a dotted path imported."""
    value = configured().get(name, DEFAULTS.get(name))
    return import_string(value) if isinstance(value, str) and name in HOOKS else value
