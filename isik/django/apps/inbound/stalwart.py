"""
Stalwart's webhooks (1.3) as an inbound source, its delivery refusals as bounces:

    from isik.django.apps.inbound.stalwart import declare_stalwart_source

    declare_stalwart_source("stalwart", secrets=lambda request: [settings.STALWART_WEBHOOK_KEY])

Stalwart sends `{"events": [...]}`, many at once, signed by `X-Signature` - a base64 HMAC-SHA256 of the body, with
no time in it. Each event is written down as its own (`events=`). Its `id` is Stalwart's counter, numbered again
when a retry is rebuilt and after a restart, so the event's id here is its content without it (`content_id()`):
the same event sent again is written down once.

The source handles `BOUNCES` itself - `delivery.dsn-perm-fail`, the one event a permanent failure always is, one per
recipient and the only one holding the reply's enhanced status - sending `email_bounced` for each
(`isik.django.bounces`) inside the transaction marking the event handled. A refusal also sends
`delivery.rcpt-to-rejected`, `-mail-from-rejected` or `-message-rejected`, without its enhanced status, and a
temporary one only those: leave them out of the webhook's events, or a project's own handler reads them. Every
other type it receives is written down and left to a handler of the project's - send Stalwart only the types wanted.

Stalwart's webhook sends only the events listed with `eventsPolicy` "include". The failures of Stalwart's own
delivery reports come too, their sender "<>".
"""

import logging
import re
from datetime import datetime

from isik.django.apps.inbound.choices import PayloadKept
from isik.django.apps.inbound.sources import BodySignature, content_id, declare_source, handles
from isik.django.bounces import Bounce, BounceStage, email_bounced


logger = logging.getLogger(__name__)


# The event a permanent failure is - one per recipient, whatever refused it, written as `REFUSED` or `DNS_FAILED`.
BOUNCES = ("delivery.dsn-perm-fail",)
# A server's refusal, as Stalwart writes it: where in sending, the reply's code, its enhanced status ("0.0.0" for a
# reply without one) and its text.
REFUSED = re.compile(
    r"Unexpected response for (?P<stage>RCPT TO|MAIL FROM|DATA)(?::<[^>]*>)?: Code: (?P<code>\d+), "
    r"Enhanced code: (?P<enhanced>\d\.\d{1,3}\.\d{1,3}), Message: (?P<text>.*)",
    re.DOTALL,
)
STAGES = {"RCPT TO": BounceStage.RCPT_TO, "MAIL FROM": BounceStage.MAIL_FROM, "DATA": BounceStage.DATA}
# Where no server could be asked - the recipient's domain has none - as Stalwart writes it.
DNS_FAILED = "DNS lookup failed: "


def declare_stalwart_source(
    name, *, secrets, header="X-Signature", partition=None, payload_kept=PayloadKept.WITH_THE_EVENT
):
    """
    Declares Stalwart's webhooks the source `name` (`declare_source()`), verified by `secrets(request)` - the
    webhook's signature key - and handling its `BOUNCES`. Returns the `Source`.
    """
    source = declare_source(
        name,
        verifier=BodySignature(header=header, secrets=secrets, encoding="base64"),
        events=lambda request, payload: payload["events"],
        event_id=lambda request, event: content_id(event, leaving_out=("id",)),
        event_type=lambda request, event: event["type"],
        partition=partition,
        payload_kept=payload_kept,
    )
    handles(name, *BOUNCES)(bounced)
    return source


def bounced(event):
    """A Stalwart bounce event's handler: sends `email_bounced` for each of its bounces."""
    for bounce in bounces_of(event.payload):
        email_bounced.send(sender=bounced, bounce=bounce)


def bounces_of(event):
    """
    The bounce a Stalwart event - one of `{"events": [...]}` - is: a permanent failure for one recipient, a server's
    refusal at its stage, or a domain no lookup found (5.1.2; 5.1.10 for a null MX). Empty for any other event, and
    for a failure written in a form not read here, which is logged.
    """
    if event.get("type") not in BOUNCES:
        return []
    data = event.get("data") or {}
    text = data.get("details") or ""
    refused = REFUSED.fullmatch(text)
    if refused is not None:
        code = int(refused["code"])
        stage, enhanced, text = STAGES[refused["stage"]], refused["enhanced"], refused["text"]
        enhanced = None if enhanced == "0.0.0" else enhanced
    elif text.startswith(DNS_FAILED):
        code, stage = None, BounceStage.RCPT_TO
        enhanced = "5.1.10" if "null MX" in text else "5.1.2"
    else:
        logger.warning("A Stalwart permanent failure this doesn't read: %r", text)
        return []
    return [
        Bounce(
            address=data["to"],
            stage=stage,
            code=code,
            enhanced=enhanced,
            text=text,
            permanent=True,
            when=datetime.fromisoformat(event["createdAt"]),
            sender=data.get("from"),
            hostname=data.get("hostname"),
        )
    ]
