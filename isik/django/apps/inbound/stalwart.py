"""
Stalwart's webhook events (1.3) read as bounces - the built-in `stalwart` mail-report adapter
(`mail_reports.StalwartReports`).

Stalwart sends `{"events": [...]}`, many at once, signed by `X-Signature` - a base64 HMAC-SHA256 of the body, with
no time in it. Its `id` is Stalwart's counter, numbered again when a retry is rebuilt and after a restart, so an
event's id here is its content without it (`content_id()`): the same event sent again is written down once.

`BOUNCES` - `delivery.dsn-perm-fail`, the one event a permanent failure always is, one per recipient and the only one
holding the reply's enhanced status - is read as a bounce. A refusal also sends `delivery.rcpt-to-rejected`,
`-mail-from-rejected` or `-message-rejected`, without its enhanced status, and a temporary one only those: leave
them out of the webhook's events. Stalwart's webhook sends only the events listed with `eventsPolicy` "include". The
failures of Stalwart's own delivery reports come too, their sender "<>".
"""

import logging
import re
from datetime import datetime

from isik.django.bounces import Bounce, BounceStage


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


def bounces_of(event):
    """
    The bounce a Stalwart event - one of `{"events": [...]}` - reports: a permanent failure for one recipient, a
    server's refusal at its stage, or a domain no lookup found (5.1.2; 5.1.10 for a null MX). Empty for any other
    event, and for a failure written in a form not read here, which is logged.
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
            reported=True,
        )
    ]
