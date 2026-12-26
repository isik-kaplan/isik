"""Stalwart's webhooks: many events a request, a base64 body signature, ids out of content, and bounces."""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, TestCase

from isik.django.apps.inbound import pipeline
from isik.django.apps.inbound.models import InboundEvent
from isik.django.apps.inbound.sources import BodySignature, Unverified, content_id, sources
from isik.django.apps.inbound.stalwart import BOUNCES, bounced, bounces_of
from isik.django.bounces import Bounce, BounceStage, email_bounced
from tests.testapp.inbound_sources import STALWART_KEY


pytestmark = pytest.mark.django_db


def rejected(to="a@example.com", code=550, details="5.1.1 No such user", **data):
    return {
        "id": "1766829600120",
        "createdAt": "2026-12-27T10:00:00Z",
        "type": "delivery.rcpt-to-rejected",
        "data": {
            "spanId": 77,
            "hostname": "mx.example.com",
            "to": to,
            "code": code,
            "details": details,
            "elapsed": 12,
            "queueId": 9,
            "from": "us@example.com",
            **data,
        },
    }


def signature(body, key=STALWART_KEY):
    return base64.b64encode(hmac.new(key.encode(), body, hashlib.sha256).digest()).decode()


def post(events, key=STALWART_KEY, raw=None):
    body = raw if raw is not None else json.dumps({"events": events}).encode()
    with TestCase.captureOnCommitCallbacks(execute=True):
        return Client().post(
            "/in/stalwart/", body, content_type="application/json", headers={"X-Signature": signature(body, key)}
        )


@pytest.fixture
def asked(monkeypatch):
    from isik.django.apps.inbound import tasks

    asked = []
    monkeypatch.setattr(tasks.process, "delay", lambda partition, event_id: asked.append(event_id))
    return asked


@pytest.fixture
def seen():
    seen = []

    def note(sender, bounce, **kwargs):
        seen.append((sender, bounce))

    email_bounced.connect(note)
    yield seen
    email_bounced.disconnect(note)


class TestReceiving:
    def test_each_event_is_written_down_as_its_own(self, asked):
        delivered = {"id": "2", "createdAt": "2026-12-27T10:00:01Z", "type": "delivery.delivered", "data": {}}

        assert post([rejected(), delivered]).status_code == 200

        events = InboundEvent.objects.order_by("event_type")
        assert [(event.event_type, event.payload) for event in events] == [
            ("delivery.delivered", delivered),
            ("delivery.rcpt-to-rejected", rejected()),
        ]
        assert [event.event_id for event in events] == [
            content_id(delivered, leaving_out=("id",)),
            content_id(rejected(), leaving_out=("id",)),
        ]
        assert len(asked) == 2

    def test_the_same_event_numbered_again_is_written_once(self, asked):
        post([rejected()])
        post([rejected() | {"id": "1766829600999"}])

        assert InboundEvent.objects.count() == 1

    def test_no_events(self, asked):
        assert post([]).status_code == 200
        assert not InboundEvent.objects.exists()

    def test_one_unreadable_event_writes_none(self, asked):
        answered = post([rejected(), {"id": "3", "data": {}}])

        assert (answered.status_code, answered.json()["code"]) == (400, "unreadable")
        assert not InboundEvent.objects.exists()

    def test_a_body_without_events_is_unreadable(self, asked):
        answered = post(None, raw=json.dumps({"event": []}).encode())

        assert answered.status_code == 400

    def test_signed_by_another_key_is_refused(self, asked):
        answered = post([rejected()], key="another")

        assert (answered.status_code, answered.json()["code"]) == (401, "unverified")
        assert not InboundEvent.objects.exists()

    def test_the_source_takes_the_bounce_types(self):
        source = sources["stalwart"]
        assert (source.verifier.header, source.payload_kept, source.partition) == (
            "X-Signature",
            "with_the_event",
            None,
        )
        from isik.django.apps.inbound.sources import handler_for

        assert all(handler_for("stalwart", each) is bounced for each in BOUNCES)
        assert handler_for("stalwart", "delivery.delivered") is None


class TestHandling:
    def test_a_bounce_event_sends_email_bounced(self, asked, seen):
        post([rejected()])
        event = InboundEvent.objects.get()

        assert pipeline.process(None, str(event.pk)).state == "processed"
        [(sender, bounce)] = seen
        assert sender is bounced
        assert bounce == Bounce(
            address="a@example.com",
            stage=BounceStage.RCPT_TO,
            code=550,
            enhanced="5.1.1",
            text="5.1.1 No such user",
            permanent=True,
            when=datetime(2026, 12, 27, 10, 0, tzinfo=UTC),
            sender="us@example.com",
            hostname="mx.example.com",
        )


class TestBouncesOf:
    def test_types_and_stages(self):
        assert BOUNCES == {
            "delivery.rcpt-to-rejected": BounceStage.RCPT_TO,
            "delivery.mail-from-rejected": BounceStage.MAIL_FROM,
            "delivery.message-rejected": BounceStage.DATA,
            "delivery.dsn-perm-fail": BounceStage.RCPT_TO,
        }

    def failed(self, details):
        return {
            "createdAt": "2026-12-27T10:00:00Z",
            "type": "delivery.dsn-perm-fail",
            "data": {"to": "a@nowhere.example", "hostname": "nowhere.example", "details": details, "from": "us@x.com"},
        }

    def test_a_domain_not_found_is_no_such_address(self):
        [bounce] = bounces_of(self.failed("DNS lookup failed: Domain not found: NXDomain"))

        assert bounce == Bounce(
            address="a@nowhere.example",
            stage=BounceStage.RCPT_TO,
            code=None,
            enhanced="5.1.2",
            text="DNS lookup failed: Domain not found: NXDomain",
            permanent=True,
            when=datetime(2026, 12, 27, 10, 0, tzinfo=UTC),
            sender="us@x.com",
            hostname="nowhere.example",
        )
        assert bounce.against_address is True

    def test_a_null_mx_takes_no_mail(self):
        [bounce] = bounces_of(self.failed("DNS lookup failed: Domain does not accept messages (null MX)"))

        assert (bounce.enhanced, bounce.permanent) == ("5.1.10", True)

    def test_its_sender_and_host_may_be_unknown(self):
        event = self.failed("DNS lookup failed: x")
        del event["data"]["from"], event["data"]["hostname"]

        [bounce] = bounces_of(event)
        assert (bounce.sender, bounce.hostname) == (None, None)

    @pytest.mark.parametrize("details", ["Unexpected SMTP Response: 550 no", "", None, "dns lookup failed: x"])
    def test_any_other_permanent_failure_was_reported_already(self, details):
        assert bounces_of(self.failed(details)) == []

    def test_a_recipient_refused_for_now(self):
        [bounce] = bounces_of(rejected(code=452, details="Mailbox full"))
        assert (bounce.permanent, bounce.enhanced, bounce.against_address) == (False, None, False)

    def test_the_message_refused_names_every_recipient_of_the_attempt(self):
        event = rejected() | {"type": "delivery.message-rejected"}
        event["data"]["to"] = ["a@example.com", "b@example.com"]

        found = bounces_of(event)
        assert [(bounce.address, bounce.stage, bounce.against_address) for bounce in found] == [
            ("a@example.com", BounceStage.DATA, False),
            ("b@example.com", BounceStage.DATA, False),
        ]

    def test_a_refusal_with_no_reply_of_its_own_reads_what_caused_it(self):
        event = {
            "createdAt": "2026-12-27T10:00:00Z",
            "type": "delivery.mail-from-rejected",
            "data": {
                "to": ["a@example.com"],
                "causedBy": {
                    "type": "smtp.error",
                    "data": {"details": "Unexpected SMTP Response", "code": 553, "reason": "5.7.1 Not allowed"},
                },
            },
        }

        [bounce] = bounces_of(event)
        assert (bounce.stage, bounce.code, bounce.text, bounce.enhanced, bounce.permanent) == (
            BounceStage.MAIL_FROM,
            553,
            "5.7.1 Not allowed",
            "5.7.1",
            True,
        )
        assert (bounce.sender, bounce.hostname) == (None, None)

    def test_a_cause_with_details_alone(self):
        event = {
            "createdAt": "2026-12-27T10:00:00Z",
            "type": "delivery.message-rejected",
            "data": {"to": ["a@example.com"], "causedBy": {"type": "smtp.error", "data": {"details": "Rate Limited"}}},
        }

        [bounce] = bounces_of(event)
        assert (bounce.code, bounce.text, bounce.permanent) == (None, "Rate Limited", False)

    def test_a_refusal_saying_nothing(self):
        event = {"createdAt": "2026-12-27T10:00:00Z", "type": "delivery.message-rejected", "data": {"to": "a@x.com"}}

        [bounce] = bounces_of(event)
        assert (bounce.code, bounce.text) == (None, "")

    def test_its_own_code_over_its_causes(self):
        event = rejected(causedBy={"type": "smtp.error", "data": {"code": 421, "reason": "other"}})

        [bounce] = bounces_of(event)
        assert (bounce.code, bounce.text) == (550, "5.1.1 No such user")

    @pytest.mark.parametrize("event", [{"type": "delivery.delivered", "data": {}}, {"data": {}}])
    def test_none_for_an_event_that_is_no_refusal(self, event):
        assert bounces_of(event) == []

    def test_none_for_a_refusal_naming_no_recipient(self):
        assert bounces_of({"createdAt": "2026-12-27T10:00:00Z", "type": "delivery.message-rejected"}) == []


def request_with(body, **headers):
    return SimpleNamespace(body=body, headers=headers)


class TestBodySignature:
    def test_base64(self):
        verifier = BodySignature(header="X-Signature", secrets=lambda request: ["old", "k"], encoding="base64")
        verifier.verify(request_with(b"body", **{"X-Signature": signature(b"body", "k")}))

    def test_hex(self):
        verifier = BodySignature(header="X-Sig", secrets=lambda request: ["k"], encoding="hex")
        given = hmac.new(b"k", b"body", hashlib.sha256).hexdigest()
        verifier.verify(request_with(b"body", **{"X-Sig": given}))

    def test_another_body_is_refused(self):
        verifier = BodySignature(header="X-Sig", secrets=lambda request: ["k"], encoding="base64")
        with pytest.raises(Unverified, match=r"^X-Sig matches none of the source's secrets\.$"):
            verifier.verify(request_with(b"other", **{"X-Sig": signature(b"body", "k")}))

    def test_an_empty_secret_never_matches(self):
        verifier = BodySignature(header="X-Sig", secrets=lambda request: [""], encoding="base64")
        with pytest.raises(Unverified):
            verifier.verify(request_with(b"body", **{"X-Sig": signature(b"body", "")}))

    def test_no_signature(self):
        verifier = BodySignature(header="X-Sig", secrets=lambda request: ["k"], encoding="hex")
        with pytest.raises(Unverified, match=r"^The request carries no X-Sig\.$"):
            verifier.verify(request_with(b"body"))

    def test_an_encoding_it_doesnt_know(self):
        with pytest.raises(ImproperlyConfigured, match=r"^BodySignature's encoding is hex or base64, not 'b32'\.$"):
            BodySignature(header="X-Sig", secrets=lambda request: [], encoding="b32")

    def test_the_secrets_are_asked_with_the_request(self):
        asked = []
        verifier = BodySignature(header="X-Sig", secrets=lambda request: asked.append(request) or ["k"], encoding="hex")
        request = request_with(b"body", **{"X-Sig": hmac.new(b"k", b"body", hashlib.sha256).hexdigest()})
        verifier.verify(request)
        assert asked == [request]


class TestContentId:
    def test_the_same_content_in_any_order(self):
        assert content_id({"a": 1, "b": [1, 2]}) == content_id({"b": [1, 2], "a": 1})

    def test_written_one_way(self):
        written = json.dumps({"a": 1, "b": "é"}, sort_keys=True, separators=(",", ":")).encode()
        assert content_id({"b": "é", "a": 1}) == hashlib.sha256(written).hexdigest()

    def test_leaving_out_keys(self):
        assert content_id({"id": 1, "a": 2}, leaving_out=("id",)) == content_id({"a": 2})
        assert content_id({"id": 1, "a": 2}) != content_id({"a": 2})


class TestDeclaring:
    @pytest.fixture
    def declared(self):
        from isik.django.apps.inbound import sources as module

        names = []
        yield names
        for name in names:
            module.sources.pop(name, None)
            for key in [key for key in module.handlers if key[0] == name]:
                del module.handlers[key]

    def test_what_it_declares(self, declared):
        from isik.django.apps.inbound.choices import PayloadKept
        from isik.django.apps.inbound.sources import handler_for
        from isik.django.apps.inbound.stalwart import declare_stalwart_source

        def secrets(request):
            return ["k"]

        def partition(request):
            return "p1"

        declared.append("stalwart-own")
        source = declare_stalwart_source(
            "stalwart-own", secrets=secrets, header="X-Own", partition=partition, payload_kept=PayloadKept.UNTIL_HANDLED
        )

        assert source is sources["stalwart-own"]
        assert (source.name, source.partition, source.payload_kept) == ("stalwart-own", partition, "until_handled")
        assert (source.verifier.header, source.verifier.secrets) == ("X-Own", secrets)
        assert source.verifier.encode(b"\x01") == "AQ=="
        assert source.events("request", {"events": [1, 2]}) == [1, 2]
        assert source.event_id("request", rejected()) == content_id(rejected(), leaving_out=("id",))
        assert source.event_type("request", rejected()) == "delivery.rcpt-to-rejected"
        assert source.identifies_events is True
        assert all(handler_for("stalwart-own", each) is bounced for each in BOUNCES)
        assert handler_for("stalwart-own", "delivery.delivered") is None

    def test_its_defaults(self, declared):
        from isik.django.apps.inbound.stalwart import declare_stalwart_source

        declared.append("stalwart-plain")
        source = declare_stalwart_source("stalwart-plain", secrets=lambda request: ["k"])

        assert (source.verifier.header, source.partition, source.payload_kept) == (
            "X-Signature",
            None,
            "with_the_event",
        )

    def test_a_sources_events_are_asked_with_the_request(self, declared, asked):
        from isik.django.apps.inbound.sources import SharedSecret, declare_source

        declared.append("many")
        declare_source(
            "many",
            verifier=SharedSecret(header="X-Key", secrets=lambda request: ["k"]),
            events=lambda request, payload: [{"n": n, "from": request.headers["X-From"]} for n in payload],
            event_id=lambda request, event: f"{event['from']}-{event['n']}",
            event_type=lambda request, event: "counted",
        )
        with TestCase.captureOnCommitCallbacks(execute=True):
            answered = Client().post(
                "/in/many/", json.dumps([1, 2]), content_type="application/json", headers={"X-Key": "k", "X-From": "s"}
            )

        assert answered.status_code == 200
        assert sorted(InboundEvent.objects.values_list("event_id", flat=True)) == ["s-1", "s-2"]
