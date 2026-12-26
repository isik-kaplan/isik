"""The email senders: plain text left unescaped, the recipient's language, MJML, and a template that isn't there."""

from types import SimpleNamespace

import pytest
from django.core import mail
from django.template import TemplateDoesNotExist
from django.utils import translation

from isik.django.apps.notifications import pipeline
from isik.django.apps.notifications.audience.helpers import subscribe
from isik.django.apps.notifications.channels import email as email_module
from isik.django.apps.notifications.channels.email import language_of, recipient_of
from isik.django.apps.notifications.kinds import raise_notice
from isik.django.apps.notifications.models import Delivery, DeliveryAttempt, DeliveryState
from isik.django.conf import isik_areas
from tests.django.apps.notifications.test_pipeline import fan_out


pytestmark = pytest.mark.django_db

NAME = "Bob's CI & <deploy>"


@pytest.fixture
def reminded(alice, dispatched, django_capture_on_commit_callbacks):
    """An email delivery of a reminder about NAME, to alice."""
    subscribe(alice, "parcel_reminder")
    notice = raise_notice("parcel_reminder", variant="daily", snapshot={"name": NAME})
    fan_out(django_capture_on_commit_callbacks)
    return Delivery.objects.get(notice=notice, channel="email")


class TestPlainTextIsLeftAlone:
    def test_the_subject_and_body_unescaped_and_the_html_escaped(self, reminded):
        assert pipeline.send(reminded.pk).state == DeliveryState.SENT

        [message] = mail.outbox
        assert message.subject == f"Reminder for {NAME}"
        assert message.body == f"{NAME} in en-us\n"
        assert message.alternatives[0].content == "<p>Bob&#x27;s CI &amp; &lt;deploy&gt;</p>\n"


class TestTheRecipientsLanguage:
    def test_their_own_when_they_have_one(self, reminded, settings):
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "RECIPIENT_LANGUAGE": lambda user: "de",
        }

        pipeline.send(reminded.pk)

        assert mail.outbox[0].body == f"{NAME} in de\n"

    def test_the_sites_when_they_have_none(self, reminded, settings):
        asked = []
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "RECIPIENT_LANGUAGE": lambda user: asked.append(user.username) or None,
        }

        pipeline.send(reminded.pk)

        assert asked == ["alice"]
        assert mail.outbox[0].body == f"{NAME} in en-us\n"

    def test_an_address_belonging_to_nobody_is_written_in_the_sites(self, reminded, settings):
        asked = []
        isik_areas(settings).NOTIFICATIONS = {**isik_areas(settings).NOTIFICATIONS, "RECIPIENT_LANGUAGE": asked.append}
        reminded.email.user_id = None
        reminded.email.save()

        pipeline.send(reminded.pk)

        assert asked == []

    def test_a_projects_own_sender_is_in_it_too(self, reminded, settings):
        seen = []
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "RECIPIENT_LANGUAGE": lambda user: "de",
            "EMAIL_SENDER": lambda delivery, notice, address: seen.append((translation.get_language(), address)),
        }

        assert pipeline.send(reminded.pk).state == DeliveryState.SENT
        assert seen == [("de", "alice@example.com")]
        assert translation.get_language() == "en-us"

    @pytest.mark.parametrize(
        ("user", "language"),
        [
            (SimpleNamespace(language="de"), "de"),
            (SimpleNamespace(language=""), None),
            (SimpleNamespace(language=None), None),
            (SimpleNamespace(), None),
        ],
    )
    def test_the_default_reads_a_language_only_when_one_is_set(self, user, language):
        assert language_of(user) == language


class TestTheSharedContext:
    def test_every_email_starts_from_it_and_the_kinds_own_wins(self, reminded, settings, monkeypatch):
        asked, rendered = [], []
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "EMAIL_CONTEXT": lambda delivery, notice: (
                asked.append((delivery.pk, notice.pk)) or {"site_name": "Acme", "data": "shadowed"}
            ),
        }
        original = email_module.plain
        monkeypatch.setattr(
            email_module, "plain", lambda name, context: rendered.append(context) or original(name, context)
        )

        pipeline.send(reminded.pk)

        assert asked == [(reminded.pk, reminded.notice_id)]
        assert {(context["site_name"], context["data"]["name"]) for context in rendered} == {("Acme", NAME)}


class TestTheRecipient:
    @pytest.fixture
    def rendered(self, monkeypatch):
        contexts = []
        original = email_module.plain
        monkeypatch.setattr(
            email_module, "plain", lambda name, context: contexts.append(context) or original(name, context)
        )
        return contexts

    def test_every_email_knows_who_it_is_to_and_where(self, reminded, rendered, alice):
        pipeline.send(reminded.pk)

        assert {(context["recipient"], context["address"]) for context in rendered} == {(alice, "alice@example.com")}

    def test_an_address_belonging_to_nobody_is_to_no_one(self, reminded, rendered):
        reminded.email.user_id = None
        reminded.email.save()

        pipeline.send(reminded.pk)

        assert {(context["recipient"], context["address"]) for context in rendered} == {(None, "alice@example.com")}

    def test_they_win_over_the_shared_context(self, reminded, rendered, settings, alice):
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "EMAIL_CONTEXT": lambda delivery, notice: {"recipient": "shadowed", "address": "shadowed"},
        }

        pipeline.send(reminded.pk)

        assert {(context["recipient"], context["address"]) for context in rendered} == {(alice, "alice@example.com")}

    def test_read_once_for_a_delivery(self, reminded, alice, django_assert_num_queries):
        delivery = Delivery.objects.select_related("email").get(pk=reminded.pk)

        with django_assert_num_queries(1):
            assert recipient_of(delivery) == alice
            assert recipient_of(delivery) == alice


class TestMjml:
    def test_its_html_from_the_mjml_template(self, reminded, settings):
        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "EMAIL_SENDER": "isik.django.apps.notifications.channels.email.send_from_mjml_templates",
        }

        pipeline.send(reminded.pk)

        [message] = mail.outbox
        assert message.subject == f"Reminder for {NAME}"
        html = message.alternatives[0].content
        assert html.startswith("<!doctype html>")
        assert "Bob&#x27;s CI &amp; &lt;deploy&gt;" in html


class TestATemplateThatIsntThere:
    def test_fails_the_delivery_for_good(self, monkeypatch, reminded, settings):
        def missing(name, context):
            raise TemplateDoesNotExist(name)

        monkeypatch.setattr(email_module, "plain", missing)

        failed = pipeline.send(reminded.pk)

        assert failed.state == DeliveryState.ABANDONED
        attempt = DeliveryAttempt.objects.get()
        assert attempt.error == "No template notifications/parcel_reminder/subject.txt."
        assert attempt.request == {"to": "alice@example.com"}


class TestARefusal:
    """An email a server refused: its bounces kept on the attempt, permanent where one is, and sent as email_bounced."""

    @pytest.fixture
    def bounced(self):
        from isik.django.bounces import email_bounced

        seen = []

        def note(sender, bounce, **kwargs):
            seen.append((sender, bounce))

        email_bounced.connect(note)
        yield seen
        email_bounced.disconnect(note)

    def refusing(self, settings, error):
        def sender(delivery, notice, address):
            raise error

        isik_areas(settings).NOTIFICATIONS = {
            **isik_areas(settings).NOTIFICATIONS,
            "EMAIL_SENDER": sender,
            "RECORD_ATTEMPTS": "all",
        }

    def test_a_recipients_5xx_is_permanent(self, reminded, settings, bounced):
        import smtplib

        self.refusing(settings, smtplib.SMTPRecipientsRefused({"alice@example.com": (550, b"5.1.1 No such user")}))

        assert pipeline.send(reminded.pk).state == DeliveryState.ABANDONED

        attempt = DeliveryAttempt.objects.get(delivery=reminded)
        assert (attempt.succeeded, attempt.status_code) == (False, 550)
        assert attempt.response == {
            "bounces": [
                {
                    "address": "alice@example.com",
                    "stage": "rcpt_to",
                    "code": 550,
                    "enhanced": "5.1.1",
                    "text": "5.1.1 No such user",
                    "permanent": True,
                }
            ]
        }
        assert attempt.error.startswith("SMTPRecipientsRefused: ")
        [(sender, bounce)] = bounced
        assert sender is email_module.EmailChannel
        assert (bounce.address, bounce.against_address) == ("alice@example.com", True)

    def test_a_4xx_is_tried_again(self, reminded, settings, bounced):
        import smtplib

        self.refusing(settings, smtplib.SMTPRecipientsRefused({"alice@example.com": (452, b"4.2.2 Mailbox full")}))

        assert pipeline.send(reminded.pk).state == DeliveryState.PENDING
        assert [bounce.permanent for _sender, bounce in bounced] == [False]

    def test_the_message_refused_ends_it_without_counting_against_the_address(self, reminded, settings, bounced):
        import smtplib

        self.refusing(settings, smtplib.SMTPDataError(554, b"5.7.1 Spam"))

        assert pipeline.send(reminded.pk).state == DeliveryState.ABANDONED
        [(_sender, bounce)] = bounced
        assert (bounce.stage, bounce.against_address, bounce.address) == ("data", False, "alice@example.com")
        assert DeliveryAttempt.objects.get(delivery=reminded).request == {"to": "alice@example.com"}

    def test_an_error_that_is_no_refusal_is_tried_again_and_bounces_nothing(self, reminded, settings, bounced):
        import smtplib

        self.refusing(settings, smtplib.SMTPServerDisconnected("gone"))

        assert pipeline.send(reminded.pk).state == DeliveryState.PENDING
        assert DeliveryAttempt.objects.get(delivery=reminded).response is None
        assert bounced == []

    def test_a_sent_email_bounces_nothing(self, reminded, bounced):
        assert pipeline.send(reminded.pk).state == DeliveryState.SENT
        assert bounced == []
