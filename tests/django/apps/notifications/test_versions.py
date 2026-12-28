import json
import types

import httpx
import pytest
from django.db import connection

from isik.django.apps.notifications import pipeline
from isik.django.apps.notifications.audience.swapping import get_endpoint_kind_model, get_endpoint_model
from isik.django.apps.notifications.channels.webhook import payload
from isik.django.apps.notifications.checks import version_problems
from isik.django.apps.notifications.models import DeliveryState
from tests.django.apps.notifications import kind_named
from tests.django.apps.notifications.test_pipeline import Receiver, delivery_on, fan_out, flag


pytestmark = pytest.mark.django_db


def renamed(old, new):
    return lambda data, variant: {(old if key == new else key): value for key, value in data.items()}


@pytest.fixture
def receiver(monkeypatch):
    receiver = Receiver()
    monkeypatch.setattr(
        "isik.django.apps.notifications.channels.guard.transport", lambda: httpx.MockTransport(receiver)
    )
    return receiver


def receiver_contents(receiver):
    return [request.content for request in receiver.requests]


def endpoint_wanting(kind, **fields):
    endpoint = get_endpoint_model().objects.create(url="https://hooks.example/in", secret="s", **fields)
    get_endpoint_kind_model().objects.create(endpoint=endpoint, kind=kind_named(kind))
    return endpoint


class TestTheVersions:
    def test_one_while_none_is_declared(self, webhook_versions):
        assert (webhook_versions.current_version(), webhook_versions.oldest_version()) == (1, 1)
        assert webhook_versions.changes() == []

    def test_the_highest_declared_is_current(self, webhook_versions):
        three = webhook_versions.webhook_change(3, note="three", down={"parcel_flagged": renamed("a", "b")})
        two = webhook_versions.webhook_change(2, note="two", down={"parcel_flagged": renamed("a", "b")})

        assert webhook_versions.current_version() == 3
        assert webhook_versions.changes() == [two, three]

    def test_a_change_keys_its_steps_by_the_kinds_name(self, webhook_versions):
        from isik.django.apps.notifications.kinds import KindName

        step = renamed("a", "b")
        change = webhook_versions.webhook_change(2, note="two", down=[(KindName("parcel_flagged", ()), step)])

        assert change == webhook_versions.WebhookChange(2, "two", {"parcel_flagged": step})
        assert type(next(iter(change.down))) is str

    def test_retiring_keeps_the_versions_from_there(self, webhook_versions):
        webhook_versions.retire_webhook_versions(below=3)

        assert webhook_versions.oldest_version() == 3


class TestSteppingDown:
    def test_through_each_change_above_the_version_newest_first(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: data + ["to 1"]})
        webhook_versions.webhook_change(3, note="", down={"parcel_flagged": lambda data, variant: data + ["to 2"]})

        assert webhook_versions.stepped_down("parcel_flagged", None, [], 1) == ["to 2", "to 1"]
        assert webhook_versions.stepped_down("parcel_flagged", None, [], 2) == ["to 2"]
        assert webhook_versions.stepped_down("parcel_flagged", None, [], 3) == []

    def test_a_kind_a_change_doesnt_name_passes_through(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_shipped": lambda data, variant: "changed"})

        assert webhook_versions.stepped_down("parcel_flagged", None, {"a": 1}, 1) == {"a": 1}

    def test_each_step_told_the_variant(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: variant})

        assert webhook_versions.stepped_down("parcel_flagged", "lost", {}, 1) == "lost"


def delivered(version, snapshot, previous):
    notice = types.SimpleNamespace(
        kind=types.SimpleNamespace(name="parcel_flagged"),
        variant="lost",
        occurred_at="2026-12-28T00:00:00Z",
        subject_label="testapp.parcel",
        subject_id="1",
        subject_partition=None,
        snapshot=snapshot,
        previous=previous,
    )
    return types.SimpleNamespace(id="d-1", notice=notice, webhook=types.SimpleNamespace(webhook_version=version))


class TestThePayload:
    def test_its_version_and_its_data_and_previous_in_that_versions_shape(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": renamed("status", "state")})

        assert payload(delivered(1, {"state": "lost"}, {"state": "new"})) == {
            "id": "d-1",
            "version": 1,
            "kind": "parcel_flagged",
            "variant": "lost",
            "occurred_at": "2026-12-28T00:00:00Z",
            "subject": {"label": "testapp.parcel", "id": "1", "partition": None},
            "data": {"status": "lost"},
            "previous": {"status": "new"},
        }
        assert list(payload(delivered(2, {"state": "lost"}, None)))[:2] == ["id", "version"]

    def test_each_step_told_the_notices_variant(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: {"variant": variant}})

        assert payload(delivered(1, {}, None))["data"] == {"variant": "lost"}

    def test_no_previous_stays_none(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: {"stepped": True}})

        assert payload(delivered(1, {}, None))["previous"] is None


class TestADelivery:
    def test_made_at_its_endpoints_version_and_sent_at_it_after_the_endpoint_moves(
        self, webhook_versions, alice, receiver, dispatched, django_capture_on_commit_callbacks
    ):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: {"old": True}})
        old, new = endpoint_wanting("parcel_flagged", webhook_version=1), endpoint_wanting("parcel_flagged")
        notice = flag(alice)
        fan_out(django_capture_on_commit_callbacks)
        get_endpoint_model().objects.filter(pk=old.pk).update(webhook_version=2)

        for delivery in notice.deliveries.filter(channel="webhook"):
            assert pipeline.send(delivery.pk).state == DeliveryState.SENT

        bodies = sorted((body["version"], body["data"]) for body in map(json.loads, receiver_contents(receiver)))
        assert bodies == [(1, {"old": True}), (2, notice.snapshot)]
        assert new.webhook_version == 2

    def test_one_made_at_a_retired_version_isnt_sent(
        self, webhook_versions, alice, receiver, dispatched, django_capture_on_commit_callbacks
    ):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: data})
        endpoint_wanting("parcel_flagged", webhook_version=1)
        notice = flag(alice)
        fan_out(django_capture_on_commit_callbacks)
        webhook_versions.retire_webhook_versions(below=2)

        sent = pipeline.send(delivery_on(notice, "webhook").pk)

        assert (sent.state, receiver.requests) == (DeliveryState.ABANDONED, [])
        assert sent.attempts.get().error == "It was made at webhook version 1, which is retired."

    def test_one_made_at_the_oldest_kept_version_is_sent(
        self, webhook_versions, alice, receiver, dispatched, django_capture_on_commit_callbacks
    ):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: data})
        endpoint_wanting("parcel_flagged", webhook_version=2)
        notice = flag(alice)
        fan_out(django_capture_on_commit_callbacks)
        webhook_versions.retire_webhook_versions(below=2)

        assert pipeline.send(delivery_on(notice, "webhook").pk).state == DeliveryState.SENT


class TestAnEndpointsVersion:
    def test_a_new_one_starts_on_the_current(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: data})

        assert get_endpoint_model().objects.create(url="https://hooks.example/in", secret="s").webhook_version == 2

    def test_a_row_written_without_one_is_on_the_first(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={"parcel_flagged": lambda data, variant: data})
        table = get_endpoint_model()._meta.db_table
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} (id, url, secret, is_active, consecutive_failures, created_at, updated_at) "
                "VALUES (gen_random_uuid(), 'https://hooks.example/raw', 's', true, 0, now(), now()) "
                "RETURNING webhook_version"
            )
            assert cursor.fetchone() == (1,)

    def test_raised_by_a_data_migration_from_under_a_version_alone(self, webhook_versions):
        from django.apps import apps

        from isik.django.apps.notifications.versions import raise_endpoint_versions

        on = {version: endpoint_wanting("parcel_flagged", webhook_version=version) for version in (1, 2, 3, 4)}

        raise_endpoint_versions(3)(apps, None)

        endpoints = get_endpoint_model().objects
        assert {version: endpoints.get(pk=endpoint.pk).webhook_version for version, endpoint in on.items()} == {
            1: 3,
            2: 3,
            3: 3,
            4: 4,
        }


class TestTheCheck:
    def test_none_declared_is_fine(self, webhook_versions):
        assert version_problems() == []

    def test_each_from_two_up_is_fine(self, webhook_versions):
        for version in (2, 3):
            webhook_versions.webhook_change(version, note="", down={"parcel_flagged": renamed("a", "b")})

        assert version_problems() == []

    def test_a_repeat_a_gap_and_a_first(self, webhook_versions):
        for version in (1, 2, 2, 4):
            webhook_versions.webhook_change(version, note="", down={"parcel_flagged": renamed("a", "b")})

        assert version_problems() == [
            "Webhook version 2 is declared more than once.",
            "Webhook version 3 isn't declared, so nothing steps a delivery down through it.",
            "Webhook version 1 is declared - version 1 is the shape before any change.",
        ]

    def test_versions_retired_may_go_undeclared(self, webhook_versions):
        webhook_versions.webhook_change(4, note="", down={"parcel_flagged": renamed("a", "b")})
        webhook_versions.retire_webhook_versions(below=3)

        assert version_problems() == []

    def test_the_one_retired_from_isnt_needed(self, webhook_versions):
        webhook_versions.webhook_change(4, note="", down={"parcel_flagged": renamed("a", "b")})
        webhook_versions.retire_webhook_versions(below=2)

        assert version_problems() == ["Webhook version 3 isn't declared, so nothing steps a delivery down through it."]

    def test_retired_past_the_current_or_below_one(self, webhook_versions):
        webhook_versions.retire_webhook_versions(below=2)
        assert version_problems() == ["Webhook versions are retired below 2, and the current one is 1."]

        webhook_versions.retire_webhook_versions(below=0)
        assert version_problems() == ["Webhook versions are retired below 0, and the current one is 1."]

    def test_a_change_of_no_kind_of_an_unknown_one_or_with_no_function(self, webhook_versions):
        webhook_versions.webhook_change(2, note="", down={})
        webhook_versions.webhook_change(3, note="", down={"nothing_like_it": renamed("a", "b"), "parcel_flagged": 1})

        assert version_problems() == [
            "Webhook version 2 changes no kind.",
            "Webhook version 3 steps nothing_like_it down, and no kind is declared by that name.",
            "Webhook version 3 steps parcel_flagged down with 1, which isn't a function.",
        ]

    def test_reported_with_the_rest(self, webhook_versions):
        from isik.django.apps.notifications.checks import notification_problems

        webhook_versions.webhook_change(3, note="", down={"parcel_flagged": renamed("a", "b")})

        assert "Webhook version 2 isn't declared, so nothing steps a delivery down through it." in (
            notification_problems()
        )
