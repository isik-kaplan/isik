"""
Stalwart's webhooks (1.3) as an inbound source, its delivery refusals as bounces:

    from isik.django.apps.inbound.stalwart import declare_stalwart_source

    declare_stalwart_source("stalwart", secrets=lambda request: [settings.STALWART_WEBHOOK_KEY])

Stalwart sends `{"events": [...]}`, many at once, signed by `X-Signature` - a base64 HMAC-SHA256 of the body, with
no time in it. Each event is written down as its own (`events=`). Its `id` is Stalwart's counter, numbered again
when a retry is rebuilt and after a restart, so the event's id here is its content without it (`content_id()`):
the same event sent again is written down once.

The source handles `BOUNCES` itself - the three refusals, and a permanent failure for a domain no lookup found -
sending `email_bounced` for each (`isik.django.bounces`) inside the transaction marking the event handled. Every
other type it receives is written down and left to a handler of the project's - send Stalwart only the types wanted.
"""

from datetime import datetime

from isik.django.apps.inbound.choices import PayloadKept
from isik.django.apps.inbound.sources import BodySignature, content_id, declare_source, handles
from isik.django.bounces import Bounce, BounceStage, email_bounced, enhanced_status, is_permanent


# The delivery events that are a refusal, and where in sending each is.
BOUNCES = {
    "delivery.rcpt-to-rejected": BounceStage.RCPT_TO,
    "delivery.mail-from-rejected": BounceStage.MAIL_FROM,
    "delivery.message-rejected": BounceStage.DATA,
    "delivery.dsn-perm-fail": BounceStage.RCPT_TO,
}
# A permanent failure's text where no server could be asked - the recipient's domain has none - as Stalwart writes it.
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
    The bounces a Stalwart event - one of `{"events": [...]}` - holds: one per recipient. A recipient's refusal names
    the recipient; a refusal of our sender or of the message, every recipient of the attempt. Empty for an event
    that's no refusal.
    """
    stage = BOUNCES.get(event.get("type"))
    if stage is None:
        return []
    data = event.get("data") or {}
    if event["type"] == "delivery.dsn-perm-fail":
        return _no_such_domain(event, data)
    # A refusal with no reply of its own says what refused it in `causedBy`: Stalwart's error, its reply inside.
    caused_by = (data.get("causedBy") or {}).get("data") or {}
    code = data.get("code", caused_by.get("code"))
    text = data.get("details") or caused_by.get("reason") or caused_by.get("details") or ""
    recipients = data.get("to") or []
    return [
        Bounce(
            address=address,
            stage=stage,
            code=code,
            enhanced=enhanced_status(text),
            text=text,
            permanent=is_permanent(code),
            when=datetime.fromisoformat(event["createdAt"]),
            sender=data.get("from"),
            hostname=data.get("hostname"),
        )
        for address in ([recipients] if isinstance(recipients, str) else recipients)
    ]


def _no_such_domain(event, data):
    """
    A permanent failure Stalwart reports as it writes the DSN: a bounce only where the recipient's domain answered
    no lookup - it doesn't exist (5.1.2) or takes no mail (null MX, 5.1.10). Any other is a server's refusal, which
    its own event reported already.
    """
    text = data.get("details")
    if not (text and text.startswith(DNS_FAILED)):
        return []
    return [
        Bounce(
            address=data["to"],
            stage=BounceStage.RCPT_TO,
            code=None,
            enhanced="5.1.10" if "null MX" in text else "5.1.2",
            text=text,
            permanent=True,
            when=datetime.fromisoformat(event["createdAt"]),
            sender=data.get("from"),
            hostname=data.get("hostname"),
        )
    ]
