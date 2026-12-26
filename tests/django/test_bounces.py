import smtplib
from datetime import UTC, datetime

import pytest

from isik.django.bounces import Bounce, BounceStage, enhanced_status, is_permanent, smtp_bounces


WHEN = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)


def bounce(**changes):
    values = dict(
        address="a@example.com",
        stage=BounceStage.RCPT_TO,
        code=550,
        enhanced="5.1.1",
        text="5.1.1 No such user",
        permanent=True,
        when=WHEN,
    )
    return Bounce(**(values | changes))


class TestAgainstAddress:
    def test_a_recipients_permanent_refusal(self):
        assert bounce().against_address is True

    def test_a_recipients_refusal_for_now(self):
        assert bounce(code=450, permanent=False).against_address is False

    @pytest.mark.parametrize("stage", [BounceStage.MAIL_FROM, BounceStage.DATA])
    def test_never_our_sender_or_our_message(self, stage):
        assert bounce(stage=stage).against_address is False


class TestAsData:
    def test_what_an_attempt_keeps(self):
        assert bounce(sender="us@example.com", hostname="mx.example.com").as_data() == {
            "address": "a@example.com",
            "stage": "rcpt_to",
            "code": 550,
            "enhanced": "5.1.1",
            "text": "5.1.1 No such user",
            "permanent": True,
        }

    def test_the_stage_is_a_str(self):
        assert type(bounce().as_data()["stage"]) is str


class TestStages:
    def test_their_values(self):
        assert [(stage.value, str(stage.label)) for stage in BounceStage] == [
            ("mail_from", "Our sender"),
            ("rcpt_to", "The recipient"),
            ("data", "The message"),
        ]

    def test_defaults(self):
        assert (bounce().sender, bounce().hostname) == (None, None)


class TestIsPermanent:
    @pytest.mark.parametrize(
        "code, permanent", [(500, True), (550, True), (599, True), (499, False), (600, False), (421, False)]
    )
    def test_a_5xx(self, code, permanent):
        assert is_permanent(code) is permanent

    def test_no_code(self):
        assert is_permanent(None) is False


class TestEnhancedStatus:
    @pytest.mark.parametrize(
        "text, found",
        [
            ("5.1.1 No such user", "5.1.1"),
            ("4.2.2 Mailbox full", "4.2.2"),
            ("2.0.0 OK", "2.0.0"),
            ("5.7.123 Denied", "5.7.123"),
            ("5.1.1", "5.1.1"),
            ("5.1.1\tTab", "5.1.1"),
            ("No such user 5.1.1", None),
            ("3.1.1 Not a class", None),
            ("5.1.1234 Too long", None),
            ("5.1.1x", None),
            ("", None),
            (None, None),
        ],
    )
    def test_at_the_start(self, text, found):
        assert enhanced_status(text) == found


class TestSmtpBounces:
    def test_each_recipient_refused(self):
        error = smtplib.SMTPRecipientsRefused(
            {"a@example.com": (550, b"5.1.1 No such user"), "b@example.com": (452, b"4.2.2 Mailbox full")}
        )

        assert smtp_bounces(error, "a@example.com", WHEN) == [
            bounce(),
            bounce(address="b@example.com", code=452, enhanced="4.2.2", text="4.2.2 Mailbox full", permanent=False),
        ]

    def test_our_sender_refused(self):
        error = smtplib.SMTPSenderRefused(553, b"5.7.1 Sender not allowed", "us@example.com")

        assert smtp_bounces(error, "a@example.com", WHEN) == [
            bounce(
                stage=BounceStage.MAIL_FROM,
                code=553,
                enhanced="5.7.1",
                text="5.7.1 Sender not allowed",
                sender="us@example.com",
            )
        ]

    def test_our_sender_refused_given_as_bytes(self):
        error = smtplib.SMTPSenderRefused(553, b"no", b"us@example.com")

        assert smtp_bounces(error, "a@example.com", WHEN)[0].sender == "us@example.com"

    def test_the_message_refused(self):
        error = smtplib.SMTPDataError(554, b"5.6.0 Message rejected")

        assert smtp_bounces(error, "a@example.com", WHEN) == [
            bounce(stage=BounceStage.DATA, code=554, enhanced="5.6.0", text="5.6.0 Message rejected")
        ]

    def test_text_not_utf8_is_read_anyway(self):
        error = smtplib.SMTPDataError(554, b"\xff refused")

        assert smtp_bounces(error, "a@example.com", WHEN)[0].text == "\ufffd refused"

    def test_text_given_as_str(self):
        error = smtplib.SMTPDataError(554, "refused")

        assert smtp_bounces(error, "a@example.com", WHEN)[0].text == "refused"

    @pytest.mark.parametrize(
        "error", [smtplib.SMTPServerDisconnected("gone"), smtplib.SMTPException("odd"), TimeoutError()]
    )
    def test_none_for_an_error_that_is_no_refusal(self, error):
        assert smtp_bounces(error, "a@example.com", WHEN) == []
