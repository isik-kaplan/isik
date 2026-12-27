"""The tasks app as Django loads it - its swappable settings, what it connects, and its own exemptions."""

import pytest

from isik.django.apps.tasks import swapping


@pytest.fixture
def restored(settings):
    """set_defaults() writes Django's settings itself - set through the fixture first, each is put back after."""
    settings.ISIK_TASKS_TASK_MODEL = settings.ISIK_TASKS_TASK_MODEL
    settings.ISIK_TASKS_RUN_MODEL = settings.ISIK_TASKS_RUN_MODEL


def test_the_models_isik_names(settings, restored):
    del settings.ISIK_TASKS_TASK_MODEL
    del settings.ISIK_TASKS_RUN_MODEL
    settings.ISIK = {
        **settings.ISIK,
        "DJANGO": {**settings.ISIK["DJANGO"], "TASKS": {"TASK_MODEL": "ops.Task", "RUN_MODEL": "ops.Run"}},
    }

    swapping.set_defaults()

    assert (settings.ISIK_TASKS_TASK_MODEL, settings.ISIK_TASKS_RUN_MODEL) == ("ops.Task", "ops.Run")


def test_ready_reads_the_declarations_and_connects_each_receiver(monkeypatch):
    from celery import signals
    from django.apps import apps

    from isik.django.apps.accounts.signals import account_deleted
    from isik.django.apps.tasks import apps as module
    from isik.django.apps.tasks import declarations, runs
    from isik.django.apps.tasks.mirror import mirror_tasks

    calls = []
    monkeypatch.setattr(declarations, "import_declarations_module", lambda: calls.append("declarations"))
    for name, signal in (
        ("post_migrate", module.post_migrate),
        ("before_task_publish", signals.before_task_publish),
        ("task_prerun", signals.task_prerun),
        ("task_postrun", signals.task_postrun),
        ("task_revoked", signals.task_revoked),
        ("account_deleted", account_deleted),
    ):
        monkeypatch.setattr(signal, "connect", lambda *args, name=name, **kwargs: calls.append((name, args, kwargs)))
    config = apps.get_app_config("isik_tasks")

    config.ready()

    assert calls == [
        "declarations",
        ("post_migrate", (mirror_tasks,), {"sender": config, "dispatch_uid": "isik_tasks_mirror"}),
        ("before_task_publish", (runs.published,), {"dispatch_uid": "isik_tasks_published"}),
        ("task_prerun", (runs.started,), {"dispatch_uid": "isik_tasks_started"}),
        ("task_postrun", (runs.finished,), {"dispatch_uid": "isik_tasks_finished"}),
        ("task_revoked", (runs.revoked,), {"dispatch_uid": "isik_tasks_revoked"}),
        ("account_deleted", (runs.account_deleted,), {"dispatch_uid": "isik_tasks_forget"}),
    ]


def test_its_writes_asking_no_if_match_and_why():
    from isik.django.apps.tasks.drf import _own_exemptions

    assert {action: exemption.reason for action, exemption in _own_exemptions().items()} == {
        "configure": "sets each choice it names to the value it names, within code's bounds - two staff racing agree",
        "cancel": "asks the run to stop - one finished meanwhile is refused, not overwritten",
        "run_again": "starts a new run from this one's input, changing nothing of this one",
    }


@pytest.mark.django_db
def test_migrating_writes_a_row_for_each_declared_task():
    from django.apps import apps

    from isik.django.apps.tasks.declarations import declared
    from isik.django.apps.tasks.swapping import get_task_model

    # Django sends post_migrate only to an app with a models module.
    assert apps.get_app_config("isik_tasks").models_module is not None
    rows = set(get_task_model()._default_manager.filter(declared=True).values_list("name", flat=True))
    assert rows == set(declared)


def test_no_models_where_the_project_names_none(settings):
    del settings.ISIK_TASKS_TASK_MODEL
    del settings.ISIK_TASKS_RUN_MODEL

    assert (swapping.get_task_model(), swapping.get_run_model()) == (None, None)
