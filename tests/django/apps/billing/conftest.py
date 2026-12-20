import json
import uuid
from datetime import timedelta

import pytest
from django.test import Client, TestCase
from django.utils import timezone

from tests.testapp.models import EmailUser


SECRET = "revenuecat-test-secret"


@pytest.fixture(autouse=True)
def urls(settings):
    settings.ROOT_URLCONF = "tests.django.apps.inbound.urls"


@pytest.fixture(autouse=True)
def handled_at_once(monkeypatch):
    """Each received event handled as its request commits, as a worker would."""
    from isik.django.apps.inbound import pipeline, tasks

    monkeypatch.setattr(tasks.process, "delay", pipeline.process)


@pytest.fixture
def alice(db):
    return EmailUser.objects.create(username="alice", email="alice@example.com")


@pytest.fixture
def carol(db):
    return EmailUser.objects.create(username="carol", email="carol@example.com")


@pytest.fixture
def bob(db):
    return EmailUser.objects.create(username="bob", email="bob@example.com")


def ms(moment):
    return int(moment.timestamp() * 1000)


@pytest.fixture
def now():
    # Whole milliseconds, as RevenueCat's stamps are.
    moment = timezone.now()
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


@pytest.fixture
def store(alice, now):
    """Posts a RevenueCat event of `event_type` - alice's monthly pro subscription sub-1, unless `fields` say
    otherwise - `at` its time and `ends` its expiry, both offsets from now. Returns the response."""

    def post(event_type, *, at=timedelta(0), ends=timedelta(days=30), secret=SECRET, event_id=None, **fields):
        event = {
            "id": event_id or str(uuid.uuid4()),
            "type": event_type,
            "app_user_id": str(alice.pk),
            "original_app_user_id": str(alice.pk),
            "aliases": [str(alice.pk)],
            "original_transaction_id": "sub-1",
            "product_id": "acme_monthly",
            "entitlement_ids": ["pro"],
            "period_type": "NORMAL",
            "event_timestamp_ms": ms(now + at),
            "expiration_at_ms": None if ends is None else ms(now + ends),
            **fields,
        }
        body = json.dumps({"api_version": "1.0", "event": event}).encode()
        with TestCase.captureOnCommitCallbacks(execute=True):
            return Client().post(
                "/in/revenuecat/", body, content_type="application/json", headers={"Authorization": secret}
            )

    return post
