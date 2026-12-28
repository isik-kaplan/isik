"""KindNarrowingViewSet - the narrowings of a partition, set, listed and lifted - and the views a narrowing moves."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from isik.django.apps.notifications.audience.swapping import (
    get_endpoint_kind_model,
    get_endpoint_model,
    get_kind_narrowing_model,
)
from isik.django.apps.notifications.models import NoticeKindPolicy
from tests.django.apps.notifications import kind_named
from tests.django.apps.notifications.api.test_api import client_for, keyed, version_of


pytestmark = pytest.mark.django_db


def narrowed_to(name, channel, policy):
    return get_kind_narrowing_model().objects.create(kind=kind_named(name), channel=channel, policy=policy)


class TestNarrowings:
    def test_setting_one_answers_with_it_and_setting_it_again_replaces_it(self, alice):
        client = client_for(alice)
        asked = {"kind": "parcel_shipped", "channel": "email", "policy": "default_off"}

        first = client.post("/narrowings/", asked, format="json")
        again = client.post("/narrowings/", {**asked, "policy": "never"}, format="json")

        row = get_kind_narrowing_model().objects.get()
        assert (first.status_code, again.status_code) == (201, 201)
        assert again.json() == {"id": str(row.pk), "kind": "parcel_shipped", "channel": "email", "policy": "never"}

    def test_a_refused_one_says_why(self, alice):
        answered = client_for(alice).post(
            "/narrowings/", {"kind": "parcel_flagged", "channel": "inbox", "policy": "default_on"}, format="json"
        )

        assert answered.status_code == 409
        assert answered.json() == {
            "detail": "parcel_flagged is default_off on inbox, and a narrowing only lowers it.",
            "code": "narrowing_raises",
        }

    def test_a_policy_it_doesnt_narrow_to_is_refused(self, alice):
        answered = client_for(alice).post(
            "/narrowings/", {"kind": "parcel_shipped", "channel": "email", "policy": "mandatory"}, format="json"
        )

        assert answered.status_code == 400
        assert list(answered.json()) == ["policy"]

    def test_listed_by_kind_then_channel(self, alice):
        narrowed_to("parcel_shipped", "inbox", "never")
        narrowed_to("parcel_shipped", "email", "default_off")
        narrowed_to("parcel_flagged", "inbox", "never")

        listed = client_for(alice).get("/narrowings/").json()

        assert [(row["kind"], row["channel"]) for row in listed] == [
            ("parcel_flagged", "inbox"),
            ("parcel_shipped", "email"),
            ("parcel_shipped", "inbox"),
        ]

    def test_a_list_reads_each_ones_kind_with_it(self, alice):
        narrowed_to("parcel_shipped", "email", "never")
        client = client_for(alice)
        with CaptureQueriesContext(connection) as one:
            client.get("/narrowings/")
        narrowed_to("parcel_shipped", "inbox", "never")
        narrowed_to("parcel_flagged", "inbox", "never")
        with CaptureQueriesContext(connection) as three:
            client.get("/narrowings/")

        assert len(one) == len(three)

    def test_deleting_one_lifts_it(self, alice):
        row = narrowed_to("parcel_shipped", "email", "never")

        assert client_for(alice).delete(f"/narrowings/{row.pk}/").status_code == 204
        assert not get_kind_narrowing_model().objects.exists()

    def test_only_for_someone_signed_in(self):
        assert client_for().get("/narrowings/").status_code in (401, 403)


class TestWhatTheyMove:
    def test_the_kinds_a_person_sees(self, alice):
        narrowed_to("parcel_shipped", "email", "never")

        email = client_for(alice).get("/kinds/parcel_shipped/").json()["channels"]["email"]

        assert (email["policy"], email["may_change"]) == ("never", False)

    def test_an_endpoints_kinds_narrowed_off_the_webhook(self, alice):
        NoticeKindPolicy.objects.filter(name="parcel_reminder").update(
            channels={"inbox": "default_off", "webhook": "default_on"}
        )
        NoticeKindPolicy.objects.filter(name="parcel_flagged").update(
            channels={"inbox": "default_off", "webhook": "default_on"}
        )
        endpoint = get_endpoint_model().objects.create(url="https://hooks.example/a", secret="s")
        get_endpoint_kind_model().objects.create(endpoint=endpoint, kind=kind_named("parcel_reminder"))
        get_endpoint_kind_model().objects.create(endpoint=endpoint, kind=kind_named("parcel_flagged"))
        narrowed_to("parcel_reminder", "webhook", "never")
        client = client_for(alice)

        shown = client.get(f"/endpoints/{endpoint.pk}/").json()
        listed = client.get("/endpoints/").json()
        answered = client.patch(
            f"/endpoints/{endpoint.pk}/",
            {"kinds": [{"kind": "parcel_reminder"}]},
            format="json",
            **keyed(HTTP_IF_MATCH=version_of(client, endpoint)),
        )

        inert = [{"kind": "parcel_reminder", "label": "Parcel reminders", "variant": None}]
        assert shown["inert_kinds"] == listed[0]["inert_kinds"] == inert
        assert answered.json()["kinds"][0]["kind"][0].startswith("parcel_reminder isn't sent on webhook any more")
