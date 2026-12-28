"""
An email a mail server refused, as one type wherever it's learned - an SMTP reply while sending (`smtp_bounces()`),
or a report a mail server sends after (a provider's adapter, `isik.django.apps.inbound.stalwart`):

    from isik.django.bounces import email_bounced

    @receiver(email_bounced)
    def note(sender, bounce, **kwargs):
        if bounce.against_address:
            BadAddress.objects.get_or_create(address=bounce.address.lower())

A refusal ending a delivery and one saying the address is bad differ: a refusal of our sender (`MAIL FROM`) or of
the message after `DATA` is usually our server's or our message's, and ends the delivery without counting against
the address. `against_address` is a recipient's permanent refusal alone; `enhanced` (`5.1.1` no such mailbox,
`5.2.2` mailbox full) tells which, where the server gave one.
"""

import re
import smtplib
from dataclasses import dataclass
from datetime import datetime

from django.db import models
from django.dispatch import Signal

from isik._internal.translation import gettext_lazy


# Sent with `bounce=` for each email a server refused - by the email channel, `record_email()` and a provider's
# adapter - inside the transaction recording it, so what a receiver writes commits with it.
email_bounced = Signal()

# RFC 3463's class.subject.detail, at the start of a reply's text.
ENHANCED = re.compile(r"^([245]\.\d{1,3}\.\d{1,3})(?:\s|$)")


class BounceStage(models.TextChoices):
    """Where in sending a server refused it."""

    MAIL_FROM = "mail_from", gettext_lazy("Our sender")
    RCPT_TO = "rcpt_to", gettext_lazy("The recipient")
    DATA = "data", gettext_lazy("The message")


@dataclass(frozen=True)
class Bounce:
    """
    One recipient's email a server refused:

    - `address` - the recipient.
    - `stage` - a `BounceStage`.
    - `code` - the SMTP reply code, 550; None where the server's refusal gave none.
    - `enhanced` - the enhanced status, "5.1.1"; None where the reply gave none.
    - `text` - the reply's text.
    - `permanent` - a 5xx: sending it again gets the same answer.
    - `when` - when it was refused, aware.
    - `sender` - our address it was sent from; None where it isn't known.
    - `hostname` - the server refusing it; None where it isn't known.
    - `reported` - a mail server's report of an email it took, sent after (`isik.django.apps.inbound.mail_reports`) -
      not a refusal heard while sending. A report may be of another app's email through the same server: its
      receiver tells whether it's of one we sent.
    """

    address: str
    stage: BounceStage
    code: int
    enhanced: str
    text: str
    permanent: bool
    when: datetime
    sender: str = None
    hostname: str = None
    reported: bool = False

    @property
    def against_address(self):
        """Whether it says the address is bad - a permanent refusal of the recipient, not of our sender or message."""
        return self.permanent and self.stage == BounceStage.RCPT_TO

    def as_data(self):
        """It as JSON values - what a delivery's attempt keeps of it."""
        return {
            "address": self.address,
            "stage": str(self.stage),
            "code": self.code,
            "enhanced": self.enhanced,
            "text": self.text,
            "permanent": self.permanent,
        }


def is_permanent(code):
    """Whether the SMTP reply `code` is a permanent refusal - a 5xx."""
    return code is not None and 500 <= code < 600


def enhanced_status(text):
    """The enhanced status `text` starts with - "5.1.1" - or None."""
    found = ENHANCED.match(text) if text else None
    return found.group(1) if found else None


def _text(message):
    return message.decode(errors="replace") if isinstance(message, bytes) else str(message)


def _bounce(address, stage, code, message, when, sender=None):
    text = _text(message)
    return Bounce(
        address=address,
        stage=stage,
        code=code,
        enhanced=enhanced_status(text),
        text=text,
        permanent=is_permanent(code),
        when=when,
        sender=sender,
    )


def smtp_bounces(error, address, when):
    """
    The bounces Python's `smtplib` `error` holds of an email to `address`, refused at `when` - one per recipient
    refused, `address` alone for a refusal of our sender or of the message. Empty for an error that's no refusal
    (a dropped connection, a timeout).
    """
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return [
            _bounce(recipient, BounceStage.RCPT_TO, code, message, when)
            for recipient, (code, message) in error.recipients.items()
        ]
    if isinstance(error, smtplib.SMTPSenderRefused):
        return [_bounce(address, BounceStage.MAIL_FROM, error.smtp_code, error.smtp_error, when, _text(error.sender))]
    if isinstance(error, smtplib.SMTPDataError):
        return [_bounce(address, BounceStage.DATA, error.smtp_code, error.smtp_error, when)]
    return []
