from importlib import import_module
from importlib.util import find_spec

import pytest
from celery import current_app
from django.apps import apps

from isik.django import scheduling
from isik.django.apps.tasks.declarations import NOTHING_DONE


@pytest.mark.django_db
def test_each_of_isiks_scheduled_tasks_with_nothing_to_do_says_so():
    for app in apps.get_app_configs():
        if find_spec(f"{app.name}.tasks"):
            import_module(f"{app.name}.tasks")
    answered = {
        each.name: current_app.tasks[each.task](*each.args, **each.kwargs)
        for each in scheduling.declared_tasks().values()
        if each.task.startswith("isik.")
    }

    assert set(answered) == {each.name for own in scheduling.ISIK_TASKS.values() for each in own}
    assert {name: answer for name, answer in answered.items() if answer is not NOTHING_DONE} == {}
