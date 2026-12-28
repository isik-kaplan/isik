"""
A mail server's reports of mail it couldn't deliver, received as an inbound source and heard as `email_bounced`
(`isik.django.bounces`) - read by the adapter `BOUNCE_ADAPTER` names:

    ISIK['DJANGO']['INBOUND'] = {..., "BOUNCE_ADAPTER": "stalwart", "BOUNCE_WEBHOOK_KEY": env("BOUNCE_WEBHOOK_KEY")}

    urlpatterns = [path("inbound/email/", mail_reports.receive, name="mail-reports")]

`BOUNCE_ADAPTER` is a built-in adapter's name (`BUILT_IN`) or the dotted path of a `MailReports` subclass of the
project's; unset, there are no mail reports. The source is the adapter's `name`, declared when the app is ready: its
payload is kept only until it's handled - a mail server shared with other apps reports their mail too - and every
event type it sends is handled, a report holding no bounce dropped. Each bounce is sent with `reported=True`
(`Bounce.reported`): a receiver tells it's a report of an email we sent, and not a refusal heard while sending it.
"""

from abc import ABC, abstractmethod

from django.http import Http404
from django.utils.module_loading import import_string
from django.views.decorators.csrf import csrf_exempt

from isik.django.apps.inbound import conf
from isik.django.apps.inbound.choices import PayloadKept
from isik.django.apps.inbound.sources import BodySignature, content_id, declare_source, handles, sources
from isik.django.bounces import email_bounced


class MailReports(ABC):
    """A mail server's reports, as a source: how a request is verified, the events it holds, and their bounces."""

    # The source's name, kept with each event.
    name: str
    # f(request) -> the partition a request is for, where the inbound app sets partitions.
    partition = None

    @abstractmethod
    def verifier(self):
        """What verifies a request - its `verify(request)` raises `Unverified` for one the server didn't send."""

    @abstractmethod
    def events(self, request, payload):
        """The reports one request holds."""

    @abstractmethod
    def event_id(self, request, event):
        """A report's id - the same for it sent again."""

    @abstractmethod
    def event_type(self, request, event):
        """What the server says happened."""

    @abstractmethod
    def bounces(self, event):
        """A `Bounce` for each address the report says was refused, each `reported=True` - none for another report."""


def webhook_keys(request):
    """`BOUNCE_WEBHOOK_KEY`, read as each request is verified - none while it's unset, refusing every report."""
    key = conf.setting("BOUNCE_WEBHOOK_KEY")
    return [key] if key else []


class StalwartReports(MailReports):
    """Stalwart's webhooks (1.3) - `isik.django.apps.inbound.stalwart` - signed with `BOUNCE_WEBHOOK_KEY`."""

    name = "stalwart"

    def verifier(self):
        return BodySignature(header="X-Signature", secrets=webhook_keys, encoding="base64")

    def events(self, request, payload):
        return payload["events"]

    def event_id(self, request, event):
        # Its own id is a counter numbered again when a retry is rebuilt and after a restart.
        return content_id(event, leaving_out=("id",))

    def event_type(self, request, event):
        return event["type"]

    def bounces(self, event):
        from isik.django.apps.inbound.stalwart import bounces_of

        return bounces_of(event)


BUILT_IN = {"stalwart": StalwartReports}


class UnknownAdapter(Exception):
    """`BOUNCE_ADAPTER` names no built-in adapter, and no `MailReports` subclass at a dotted path."""


def adapter_class():
    """The adapter class `BOUNCE_ADAPTER` names - None while it's unset. One it can't find raises `UnknownAdapter`."""
    named = conf.setting("BOUNCE_ADAPTER")
    if not named:
        return None
    if named in BUILT_IN:
        return BUILT_IN[named]
    try:
        found = import_string(named)
    except ImportError as error:
        raise UnknownAdapter from error
    if not (isinstance(found, type) and issubclass(found, MailReports)):
        raise UnknownAdapter
    return found


def declare(adapter):
    """Declares `adapter`'s reports a source, every type of its events handled by sending `email_bounced`."""
    source = declare_source(
        adapter.name,
        verifier=adapter.verifier(),
        events=adapter.events,
        event_id=adapter.event_id,
        event_type=adapter.event_type,
        partition=adapter.partition,
        payload_kept=PayloadKept.UNTIL_HANDLED,
    )

    @handles(adapter.name)
    def reported(event):
        for bounce in adapter.bounces(event.payload):
            email_bounced.send(sender=type(adapter), bounce=bounce)

    return source


def declare_configured():
    """
    Declares the reports of the adapter `BOUNCE_ADAPTER` names - nothing while it's unset, or names none it can find,
    which `isik.E028` reports.
    """
    try:
        found = adapter_class()
    except UnknownAdapter:
        return
    if found is not None:
        declare(found())


@csrf_exempt
def receive(request):
    """The view a mail server posts its reports to - `BOUNCE_ADAPTER`'s source, a 404 while there's none."""
    from isik.django.apps.inbound.views import receive as receive_source

    try:
        found = adapter_class()
    except UnknownAdapter:
        found = None
    if found is None or found.name not in sources:
        raise Http404
    return receive_source(request, found.name)
