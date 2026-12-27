"""
The task and run models' swappable settings and their getters. Both models are always the project's own
(`AbstractTask`, `AbstractTaskRun`), named by `ISIK['DJANGO']['TASKS']` - there are none until it declares them.
"""

from django.apps import apps
from django.conf import settings

from isik.django.conf import give_swappable_settings


TASK_MODEL = "ISIK_TASKS_TASK_MODEL"
RUN_MODEL = "ISIK_TASKS_RUN_MODEL"


def set_defaults():
    """Gives the swappable settings what `ISIK['DJANGO']['TASKS']` names."""
    give_swappable_settings("TASKS", (TASK_MODEL, RUN_MODEL))


def get_task_model():
    """The project's task model - None when it declares none."""
    name = getattr(settings, TASK_MODEL, None)
    return apps.get_model(name) if name else None


def get_run_model():
    """The project's run model - None when it declares none."""
    name = getattr(settings, RUN_MODEL, None)
    return apps.get_model(name) if name else None
