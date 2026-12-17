"""Devices through the API: an app registers its token with no key or version, sees its own, and forgets one."""

import pytest

from isik.django.apps.notifications.audience.helpers import forget_device, register_device
from isik.django.apps.notifications.audience.models import Device
from isik.django.apps.notifications.channels import push
from isik.django.apps.notifications.choices import Platform
from isik.django.apps.notifications.drf import device_serializer
from isik.django.conf import isik_areas
from tests.django.apps.notifications.api.test_api import client_for


pytestmark = pytest.mark.django_db

ENDPOINT = "https://push.example/send/abc"
P256DH = "B" + "A" * 86
AUTH = "A" * 22


class TestDevices:
    def test_registering_one(self, alice):
        answer = client_for(alice).post(
            "/devices/", {"platform": "apns", "token": "abc", "environment": "sandbox"}, format="json"
        )

        assert answer.status_code == 201
        device = Device.objects.get()
        assert answer.json() == {
            "id": str(device.pk),
            "platform": "apns",
            "token": "abc",
            "environment": "sandbox",
            "app_id": "",
            "p256dh": "",
            "is_active": True,
            "last_seen_at": answer.json()["last_seen_at"],
        }
        assert (device.user, device.last_seen_at is not None) == (alice, True)

    def test_registering_one_registered_before_makes_it_the_callers(self, alice, bob):
        before = register_device(bob, Platform.FCM, "abc")
        Device.objects.filter(pk=before.pk).update(is_active=False)

        answer = client_for(alice).post("/devices/", {"platform": "fcm", "token": "abc"}, format="json")

        assert answer.status_code == 201
        assert answer.json()["id"] == str(before.pk)
        assert list(Device.objects.values_list("user", "is_active")) == [(alice.pk, True)]

    def test_what_it_refuses(self, alice):
        answer = client_for(alice).post("/devices/", {"platform": "pager", "token": "abc"}, format="json")

        assert answer.status_code == 400
        assert "platform" in answer.json()

    def test_registering_a_browsers_subscription(self, alice):
        answer = client_for(alice).post(
            "/devices/",
            {"platform": "web", "token": ENDPOINT, "p256dh": P256DH, "auth": AUTH},
            format="json",
        )

        assert answer.status_code == 201
        assert (answer.json()["p256dh"], "auth" in answer.json()) == (P256DH, False)
        assert Device.objects.values_list("platform", "token", "p256dh", "auth").get() == (
            "web",
            ENDPOINT,
            P256DH,
            AUTH,
        )

    def test_refusing_a_subscription_without_its_keys(self, alice):
        answer = client_for(alice).post("/devices/", {"platform": "web", "token": ENDPOINT}, format="json")

        assert answer.status_code == 400
        assert "p256dh is an uncompressed P-256 public key" in str(answer.json())
        assert not Device.objects.exists()

    def test_refusing_a_subscription_without_its_secret(self, alice):
        answer = client_for(alice).post(
            "/devices/", {"platform": "web", "token": ENDPOINT, "p256dh": P256DH}, format="json"
        )

        assert answer.status_code == 400
        assert answer.json() == {"non_field_errors": ["A web push subscription's auth is a 16-byte secret, base64url."]}

    def test_a_refusal_is_coded_as_one(self):
        serializer = device_serializer(Device)(data={"platform": "web", "token": ENDPOINT})

        assert serializer.is_valid() is False
        assert [error.code for error in serializer.errors["non_field_errors"]] == ["device_refused"]

    def test_listing_the_callers_own(self, alice, bob):
        mine = register_device(alice, Platform.APNS, "mine")
        register_device(bob, Platform.APNS, "theirs")

        assert [device["id"] for device in client_for(alice).get("/devices/").json()] == [str(mine.pk)]

    def test_forgetting_one(self, alice, bob):
        mine, theirs = register_device(alice, Platform.APNS, "mine"), register_device(bob, Platform.APNS, "theirs")
        client = client_for(alice)

        assert client.delete(f"/devices/{mine.pk}/").status_code == 204
        assert client.delete(f"/devices/{theirs.pk}/").status_code == 404
        assert list(Device.objects.values_list("token", flat=True)) == ["theirs"]

    def test_only_for_someone_signed_in(self):
        assert client_for().get("/devices/").status_code in (401, 403)
        assert client_for().get("/devices/web-push-key/").status_code in (401, 403)
        assert client_for().post("/devices/forget/", {"platform": "apns", "token": "a"}).status_code in (401, 403)


class TestForgettingByToken:
    def test_forgets_the_callers_own_with_that_token(self, alice, bob):
        register_device(alice, Platform.APNS, "mine")
        register_device(alice, Platform.APNS, "other")
        register_device(alice, Platform.FCM, "mine")
        register_device(bob, Platform.APNS, "theirs")

        answer = client_for(alice).post("/devices/forget/", {"platform": "apns", "token": "mine"}, format="json")

        assert (answer.status_code, answer.content) == (204, b"")
        assert sorted(Device.objects.values_list("platform", "token")) == [
            ("apns", "other"),
            ("apns", "theirs"),
            ("fcm", "mine"),
        ]

    def test_a_browsers_by_its_endpoint(self, alice):
        register_device(alice, Platform.WEB, ENDPOINT, p256dh=P256DH, auth=AUTH)

        answer = client_for(alice).post("/devices/forget/", {"platform": "web", "token": ENDPOINT}, format="json")

        assert answer.status_code == 204
        assert not Device.objects.exists()

    @pytest.mark.parametrize("token", ["theirs", "nowhere"])
    def test_answers_alike_whether_or_not_there_was_one(self, alice, bob, token):
        register_device(bob, Platform.APNS, "theirs")

        answer = client_for(alice).post("/devices/forget/", {"platform": "apns", "token": token}, format="json")

        assert answer.status_code == 204
        assert list(Device.objects.values_list("token", flat=True)) == ["theirs"]

    @pytest.mark.parametrize(
        ("given", "field"),
        [
            ({"token": "a"}, "platform"),
            ({"platform": "pager", "token": "a"}, "platform"),
            ({"platform": "apns"}, "token"),
        ],
    )
    def test_refuses_a_body_that_names_no_device(self, alice, given, field):
        answer = client_for(alice).post("/devices/forget/", given, format="json")

        assert answer.status_code == 400
        assert list(answer.json()) == [field]

    def test_says_whether_it_forgot_one(self, alice, bob):
        register_device(alice, Platform.APNS, "mine")
        register_device(bob, Platform.APNS, "theirs")

        assert (
            forget_device(alice, Platform.APNS, "mine"),
            forget_device(alice, Platform.APNS, "mine"),
            forget_device(alice, Platform.APNS, "theirs"),
        ) == (True, False, False)


class TestTheWebPushKey:
    def test_is_the_vapid_keys_public_half(self, alice, settings):
        from tests.django.apps.notifications.test_push import WEB

        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "PUSH": {"WEB": WEB}}

        answer = client_for(alice).get("/devices/web-push-key/")

        assert answer.status_code == 200
        assert answer.json() == {"vapid_public_key": push.vapid_public_key()}

    def test_is_null_without_web_push(self, alice, settings):
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "PUSH": {"FCM": {}}}

        assert client_for(alice).get("/devices/web-push-key/").json() == {"vapid_public_key": None}
