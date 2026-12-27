import uuid
from types import SimpleNamespace

import pytest
from celery import current_app

from isik.django.apps.tasks import declarations
from isik.django.apps.tasks.swapping import get_run_model, get_task_model
from tests.testapp import declared_tasks


class Person:
    """A signed-in person holding `names` - or, a superuser, every permission."""

    is_authenticated = True
    is_active = True

    def __init__(self, *names, superuser=False, name="Alice Liddell"):
        self.pk = uuid.uuid4()
        self.names = set(names)
        self.is_superuser = superuser
        self.name = name

    def has_perm(self, name, obj=None):
        return self.is_superuser or name in self.names

    def get_full_name(self):
        return self.name


@pytest.fixture
def person():
    return Person


@pytest.fixture
def runs(db):
    return get_run_model().objects


@pytest.fixture
def tasks(db):
    # Migrating writes a row for each declared task; a test starts from none.
    get_task_model().objects.all().delete()
    return get_task_model().objects


@pytest.fixture(autouse=True)
def nothing_called():
    declared_tasks.CALLED.clear()
    yield
    declared_tasks.CALLED.clear()


@pytest.fixture
def registry(monkeypatch):
    """The declared tasks, for a test to add to - put back after it."""
    monkeypatch.setattr(declarations, "declared", dict(declarations.declared))
    for module in ("runs", "starting", "drf", "mirror", "checks"):
        target = __import__(f"isik.django.apps.tasks.{module}", fromlist=["declared"])
        if hasattr(target, "declared"):
            monkeypatch.setattr(target, "declared", declarations.declared)
    known = set(current_app.tasks)
    yield declarations.declared
    # Celery hands back the task it has under a name, so a test's own task is new in the next test that declares it.
    for name in set(current_app.tasks) - known:
        current_app.tasks.pop(name)


class Celery:
    """What starting a run, or cancelling one, asks of Celery - written down, nothing sent."""

    def __init__(self):
        self.sent, self.revoked = [], []
        self.control = SimpleNamespace(revoke=self.revoked.append)

    def send_task(self, name, **options):
        self.sent.append((name, options))


@pytest.fixture
def celery(monkeypatch):
    from isik.django.apps.tasks import starting

    fake = Celery()
    monkeypatch.setattr(starting, "current_app", fake)
    return fake
