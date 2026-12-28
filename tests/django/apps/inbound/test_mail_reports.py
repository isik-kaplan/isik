"""Mail reports: the adapter BOUNCE_ADAPTER names, declared as a source, mounted at one view."""

import json

import pytest
from django.test import Client, TestCase

from isik.django.apps.inbound import mail_reports
from isik.django.apps.inbound import sources as sources_module
from isik.django.apps.inbound.checks import setting_problems
from isik.django.apps.inbound.models import InboundEvent
from isik.django.apps.inbound.sources import SharedSecret, handler_for, sources
from isik.django.bounces import Bounce, BounceStage
from isik.django.conf import isik_areas


pytestmark = pytest.mark.django_db


class Reports(mail_reports.MailReports):
    """A provider of a test's own: one report a request, its key in X-Key, a bounce for each "bounced" report."""

    name = "own-reports"

    def verifier(self):
        return SharedSecret(header="X-Key", secrets=mail_reports.webhook_keys)

    def events(self, request, payload):
        return [payload]

    def event_id(self, request, event):
        return event["id"]

    def event_type(self, request, event):
        return event["type"]

    def bounces(self, event):
        if event["type"] != "bounced":
            return []
        return [
            Bounce(
                address=event["to"],
                stage=BounceStage.RCPT_TO,
                code=550,
                enhanced="5.1.1",
                text="gone",
                permanent=True,
                when=None,
                reported=True,
            )
        ]


class NotReports:
    name = "not-reports"


@pytest.fixture
def adapter(settings):
    """Sets BOUNCE_ADAPTER (and BOUNCE_WEBHOOK_KEY) to what's given, forgetting the source it declares after."""
    declared = []

    def use(named, key="k", *, declare=True):
        isik_areas(settings).INBOUND = {
            **isik_areas(settings).INBOUND,
            "BOUNCE_ADAPTER": named,
            "BOUNCE_WEBHOOK_KEY": key,
        }
        if declare:
            mail_reports.declare_configured()
            declared.extend(name for name in sources if name == Reports.name)

    yield use
    for name in declared:
        sources_module.sources.pop(name, None)
        for key in [key for key in sources_module.handlers if key[0] == name]:
            del sources_module.handlers[key]


def post(body, key="k"):
    with TestCase.captureOnCommitCallbacks(execute=True):
        return Client().post("/in/email/", json.dumps(body), content_type="application/json", headers={"X-Key": key})


@pytest.fixture
def asked(monkeypatch):
    from isik.django.apps.inbound import tasks

    asked = []
    monkeypatch.setattr(tasks.process, "delay", lambda partition, event_id: asked.append(event_id))
    return asked


class TestTheAdapter:
    def test_a_built_in_by_its_name(self, adapter):
        adapter("stalwart", declare=False)

        assert mail_reports.adapter_class() is mail_reports.StalwartReports

    def test_a_projects_own_by_its_dotted_path(self, adapter):
        adapter(f"{__name__}.Reports", declare=False)

        assert mail_reports.adapter_class() is Reports

    @pytest.mark.parametrize("named", [None, ""])
    def test_none_while_unset(self, adapter, named):
        adapter(named, declare=False)

        assert mail_reports.adapter_class() is None

    @pytest.mark.parametrize("named", ["sendgrid", "no.such.Module", f"{__name__}.NotReports", f"{__name__}.post"])
    def test_one_it_cant_find_raises(self, adapter, named):
        adapter(named, declare=False)

        with pytest.raises(mail_reports.UnknownAdapter):
            mail_reports.adapter_class()

    def test_one_it_cant_find_is_a_problem_naming_the_setting_and_the_built_ins(self, adapter, monkeypatch):
        monkeypatch.setitem(mail_reports.BUILT_IN, "postmark", Reports)
        adapter("sendgrid", declare=False)

        assert setting_problems() == [
            "ISIK['DJANGO']['INBOUND']['BOUNCE_ADAPTER'] is 'sendgrid' - a built-in adapter's name (stalwart, "
            "postmark), the dotted path of a MailReports subclass, or None for no mail reports."
        ]

    def test_one_it_finds_is_none(self, adapter):
        adapter(f"{__name__}.Reports", declare=False)

        assert setting_problems() == []

    def test_one_it_cant_find_declares_nothing(self, adapter):
        before = dict(sources)
        adapter("sendgrid")

        assert sources == before


class TestTheKey:
    @pytest.mark.parametrize("key", [None, ""])
    def test_none_while_unset(self, adapter, key):
        adapter(None, key=key, declare=False)

        assert mail_reports.webhook_keys("request") == []

    def test_the_one_set(self, adapter):
        adapter(None, key="k", declare=False)

        assert mail_reports.webhook_keys("request") == ["k"]


def test_stalwarts_reports_are_signed_in_x_signature_in_base64_with_the_key():
    verifier = mail_reports.StalwartReports().verifier()

    assert (verifier.header, verifier.secrets, verifier.encode(b"\x01")) == (
        "X-Signature",
        mail_reports.webhook_keys,
        "AQ==",
    )


class TestDeclared:
    def test_as_the_adapter_reads_it_kept_until_handled(self, adapter):
        adapter(f"{__name__}.Reports")
        source = sources["own-reports"]

        assert (source.payload_kept, source.partition, source.verifier.header) == ("until_handled", None, "X-Key")
        assert source.events("request", {"id": "1"}) == [{"id": "1"}]
        assert source.event_id("request", {"id": "1"}) == "1"
        assert source.event_type("request", {"type": "bounced"}) == "bounced"
        assert handler_for("own-reports", "anything") is not None

    def test_with_the_adapters_partition(self, adapter, monkeypatch):
        def partition(request):
            return "p1"

        monkeypatch.setattr(Reports, "partition", staticmethod(partition))
        adapter(f"{__name__}.Reports")

        assert sources["own-reports"].partition is partition


class TestReceiving:
    def test_each_bounce_heard_as_the_adapters_and_reported(self, adapter, asked):
        from isik.django.apps.inbound import pipeline
        from isik.django.bounces import email_bounced

        heard = []

        def note(sender, bounce, **kwargs):
            heard.append((sender, bounce.address, bounce.reported))

        adapter(f"{__name__}.Reports")
        email_bounced.connect(note)
        try:
            assert post({"id": "1", "type": "bounced", "to": "a@gone.test"}).status_code == 200
            assert post({"id": "2", "type": "delivered"}).status_code == 200
            for event in InboundEvent.objects.order_by("event_id"):
                assert pipeline.process(None, str(event.pk)).state == "processed"
        finally:
            email_bounced.disconnect(note)

        assert heard == [(Reports, "a@gone.test", True)]
        assert list(InboundEvent.objects.order_by("event_id").values_list("source", "payload")) == [
            ("own-reports", None),
            ("own-reports", None),
        ]

    def test_with_no_key_every_report_is_refused(self, adapter):
        adapter(f"{__name__}.Reports", key=None)

        answered = post({"id": "1", "type": "bounced", "to": "a@gone.test"}, key="")

        assert answered.status_code == 401
        assert not InboundEvent.objects.exists()

    def test_the_key_read_as_each_report_comes(self, adapter, settings, asked):
        adapter(f"{__name__}.Reports", key="first")
        isik_areas(settings).INBOUND = {**isik_areas(settings).INBOUND, "BOUNCE_WEBHOOK_KEY": "second"}

        assert post({"id": "1", "type": "x"}, key="first").status_code == 401
        assert post({"id": "1", "type": "x"}, key="second").status_code == 200

    @pytest.mark.parametrize("named", [None, "sendgrid"])
    def test_nothing_received_without_an_adapter(self, adapter, named):
        adapter(named)

        assert post({"id": "1", "type": "bounced"}).status_code == 404

    def test_nothing_received_for_an_adapter_never_declared(self, adapter):
        adapter(f"{__name__}.Reports", declare=False)

        assert post({"id": "1", "type": "bounced"}).status_code == 404
