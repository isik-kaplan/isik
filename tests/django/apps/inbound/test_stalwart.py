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


def failed(details, to="nobody@gone.test", sender="admin@ours.test"):
    """A permanent failure as Stalwart 1.3.1 sends it - each form recorded from a real one."""
    return {
        "id": "17983304880105",
        "createdAt": "2026-12-27T10:00:00Z",
        "type": "delivery.dsn-perm-fail",
        "data": {
            "spanId": 348233114400587776,
            "to": to,
            "hostname": "sw-trial-hook",
            "details": details,
            "total": 0,
            "queueId": 348233114398490624,
            "queueName": "remote",
            "from": sender,
            "size": 95,
        },
    }


NO_SUCH_USER = (
    "Unexpected response for RCPT TO:<nobody@gone.test>: Code: 550, Enhanced code: 5.1.1, Message: No such user"
)


class TestHandling:
    def test_a_bounce_event_sends_email_bounced(self, asked, seen):
        post([failed(NO_SUCH_USER)])
        event = InboundEvent.objects.get()

        assert pipeline.process(None, str(event.pk)).state == "processed"
        [(sender, bounce)] = seen
        assert sender is bounced
        assert bounce == Bounce(
            address="nobody@gone.test",
            stage=BounceStage.RCPT_TO,
            code=550,
            enhanced="5.1.1",
            text="No such user",
            permanent=True,
            when=datetime(2026, 12, 27, 10, 0, tzinfo=UTC),
            sender="admin@ours.test",
            hostname="sw-trial-hook",
        )
        assert bounce.against_address is True


class TestBouncesOf:
    def test_the_one_bounce_type(self):
        assert BOUNCES == ("delivery.dsn-perm-fail",)

    @pytest.mark.parametrize(
        ("details", "stage", "code", "enhanced", "text"),
        [
            (NO_SUCH_USER, BounceStage.RCPT_TO, 550, "5.1.1", "No such user"),
            (
                "Unexpected response for RCPT TO:<full@gone.test>: Code: 552, Enhanced code: 5.2.2, "
                "Message: Mailbox full",
                BounceStage.RCPT_TO,
                552,
                "5.2.2",
                "Mailbox full",
            ),
            (
                "Unexpected response for MAIL FROM:<blocked@ours.test>: Code: 550, Enhanced code: 5.7.1, "
                "Message: Not from you",
                BounceStage.MAIL_FROM,
                550,
                "5.7.1",
                "Not from you",
            ),
            (
                "Unexpected response for DATA: Code: 554, Enhanced code: 5.6.0, Message: Looks like spam",
                BounceStage.DATA,
                554,
                "5.6.0",
                "Looks like spam",
            ),
            (
                "Unexpected response for RCPT TO:<bare@gone.test>: Code: 550, Enhanced code: 0.0.0, Message: No thanks",
                BounceStage.RCPT_TO,
                550,
                None,
                "No thanks",
            ),
            (
                "Unexpected response for DATA: Code: 554, Enhanced code: 5.7.100, Message: two\nlines",
                BounceStage.DATA,
                554,
                "5.7.100",
                "two\nlines",
            ),
        ],
    )
    def test_a_servers_refusal(self, details, stage, code, enhanced, text):
        [bounce] = bounces_of(failed(details))

        assert (bounce.stage, bounce.code, bounce.enhanced, bounce.text, bounce.permanent) == (
            stage,
            code,
            enhanced,
            text,
            True,
        )

    def test_a_domain_not_found_is_no_such_address(self):
        [bounce] = bounces_of(failed("DNS lookup failed: no MX record found.", to="a@no-such-domain.test"))

        assert bounce == Bounce(
            address="a@no-such-domain.test",
            stage=BounceStage.RCPT_TO,
            code=None,
            enhanced="5.1.2",
            text="DNS lookup failed: no MX record found.",
            permanent=True,
            when=datetime(2026, 12, 27, 10, 0, tzinfo=UTC),
            sender="admin@ours.test",
            hostname="sw-trial-hook",
        )
        assert bounce.against_address is True

    def test_a_null_mx_takes_no_mail(self):
        [bounce] = bounces_of(failed("DNS lookup failed: Domain does not accept messages (null MX)"))

        assert bounce.enhanced == "5.1.10"

    def test_stalwarts_own_report_failing_names_the_null_sender(self):
        [bounce] = bounces_of(failed("DNS lookup failed: no MX record found.", to="admin@ours.test", sender="<>"))

        assert (bounce.address, bounce.sender) == ("admin@ours.test", "<>")

    def test_its_sender_and_host_may_be_unknown(self):
        event = failed("DNS lookup failed: x")
        del event["data"]["from"], event["data"]["hostname"]

        [bounce] = bounces_of(event)
        assert (bounce.sender, bounce.hostname) == (None, None)

    @pytest.mark.parametrize(
        "details",
        [
            "Unexpected SMTP Response: 550 no",
            "",
            None,
            "dns lookup failed: x",
            "Unexpected response for RCPT TO:<a@b>: Code: 550, Enhanced code: 5.1, Message: x",
            "Unexpected response for HELO: Code: 550, Enhanced code: 5.1.1, Message: x",
            "Unexpected response for DATA: Code: x, Enhanced code: 5.1.1, Message: x",
            "Before Unexpected response for DATA: Code: 550, Enhanced code: 5.1.1, Message: x",
        ],
    )
    def test_a_form_it_doesnt_read_is_logged(self, details, caplog):
        assert bounces_of(failed(details)) == []
        assert caplog.messages == [f"A Stalwart permanent failure this doesn't read: {details or ''!r}"]

    @pytest.mark.parametrize(
        "event",
        [
            {"type": "delivery.delivered", "data": {}},
            {"data": {}},
            {"type": "delivery.rcpt-to-rejected", "data": {"to": "a@b", "code": 550, "details": "No such user"}},
        ],
    )
    def test_none_for_any_other_event(self, event):
        assert bounces_of(event) == []

    def test_an_event_without_data_is_a_form_it_doesnt_read(self):
        assert bounces_of({"type": "delivery.dsn-perm-fail"}) == []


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
