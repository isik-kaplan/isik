import pytest

from isik.django.apps.exports import exporting, registry, tasks
from tests.testapp.models import EmailUser


@pytest.fixture(autouse=True)
def built_at_once(monkeypatch):
    """Each export asked for is written as its request commits, as a worker would."""
    monkeypatch.setattr(tasks.build, "delay", exporting.build_export)


@pytest.fixture
def registered(monkeypatch):
    """The registry, for a test to change - put back after it."""
    from isik.django.apps.exports import checks

    monkeypatch.setattr(registry, "exports", dict(registry.exports))
    monkeypatch.setattr(checks, "exports", registry.exports)
    return registry.exports


@pytest.fixture
def alice(db):
    return EmailUser.objects.create_user(username="alice", email="alice@example.com", password="pw", first_name="Al")


@pytest.fixture
def bob(db):
    return EmailUser.objects.create_user(username="bob", email="bob@example.com", password="pw")
