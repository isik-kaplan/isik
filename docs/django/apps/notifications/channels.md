# Channels

A delivery goes out on one channel. Each says who a notice reaches on it and sends one delivery. A
delivery's target lives in the channel's own child row (`InboxDelivery`, `EmailDelivery`,
`WebhookDelivery`, `PushDelivery`), never in a nullable column of `Delivery`.

## inbox

One `InboxItem` per user, keyed by its delivery - so it lands once however often it's tried. Its
`payload` is `{"data": <snapshot>, "previous": <previous>}`.

It carries who acted - the notice's `actor_id` and `context`, copied - for "Ada archived the
organization". `InboxViewSet` never shows either: a staff member's id isn't the recipient's to read. Show
your own label, resolved by your own rules, in your own serializer.

### Who acted

Every notice records who acted, however it was written - by its trigger, `raise_notice()` or
`record_email()`: `actor_id` is `ACTOR_CONTEXT_KEY` (`"user"`, which isik's `HistoryContextMiddleware` and
`HistoryContextTask` set) of the history context it was written in, as text; null when nobody acted - a
migration, a command, a sweep. `context` keeps the context's `NOTICE_CONTEXT_KEYS` beside it: whatever
it takes to read `actor_id` back where a primary key alone names a different person in each partition -
the schema the actor lives in, say:

```python
ISIK = {"DJANGO": {"NOTIFICATIONS": {"NOTICE_CONTEXT_KEYS": ("user", "schema")}}}
```

Both are read where the notice is written, so changing either setting changes the trigger SQL - a
migration, like any other change to a kind. Neither reaches a webhook's payload: a user id is the
project's to send a third party, in its own payload.

## email

Sent by `EMAIL_SENDER(delivery, notice, address)`, inside the delivery's partition. Two senders ship:

- `send_from_templates` (the default) renders `notifications/<kind>/subject.txt` and `body.txt` - and
  `body.html` when it exists - with `recipient` (the user it's to, or None for an address belonging to
  nobody), `address`, `notice`, `delivery`, `data` and `previous`, over what `EMAIL_CONTEXT(delivery, notice)`
  gives every email (the site's name, say).
- `send_from_mjml_templates` is the same, its HTML from `notifications/<kind>/body.mjml` through isik's
  MJML rendering.

Both send through Django's mail with a `Message-ID` taken from the delivery's id, and both:

- render the plain-text templates with **no HTML escaping** - an apostrophe in a subject is an apostrophe -
  and `body.html` escaped, as HTML;
- need Django's template backend, which `isik.E014` checks while one of them is the sender, along with
  each email kind's `subject.txt` and `body.txt`.

A sender of your own reads the same: `delivery.email.address` and `delivery.email.user_id` on the email
delivery, and `recipient_of(delivery)` (`isik.django.apps.notifications.channels.email`) for the user, read once
per delivery.

Every sender - these, or yours - runs in the recipient's language: `RECIPIENT_LANGUAGE(user)`, by default
the user's `language` when it's set to something - an empty one means no choice was made, and the site's
language answers.

A template missing at send time fails the delivery for good - sending again finds the same nothing.

A server refusing the email - `smtplib`'s `SMTPRecipientsRefused`, `SMTPSenderRefused` or `SMTPDataError`, raised by
the sender - is a [bounce](../../bounces.md): a 5xx fails the delivery for good and a 4xx is tried again. The
attempt keeps each bounce in its `response` (`{"bounces": [...]}`, with the stage, the code and the enhanced
status) and the first one's code as its `status_code`, and `email_bounced` is sent for each in the transaction
recording the attempt. Any other error is tried again, as before. `record_email()` keeps and sends a refusal the
same way.
Point `EMAIL_SENDER` at your own sending path instead (isik never installs an `EMAIL_BACKEND`).
`EMAIL_ADDRESS(user)` picks the address - the user model's email field by default - and a user without
one gets no email.

## webhook

Every active, unparked endpoint whose `EndpointKind` rows cover the notice's kind and variant gets a
`POST` - every one of them, unless endpoints are owned.

**Owned endpoints.** When each endpoint is someone's - a user's, an organization's - set
`ENDPOINT_OWNER_FIELD` to the endpoint's lookup naming its owner's users (`"owner"`,
`"organization__members"`). An endpoint then gets only the notices whose audience holds its owner - before
any subscription: its `EndpointKind` rows are its own choice. An owner no audience holds - an application's
account, where every audience is people - is sent nothing at all: such endpoints are the deployment's, said
with `ENDPOINTS_SHARED`. Leave it unset only when every endpoint is the
deployment's, or each owner's endpoint is sent every other owner's notices. A partition doesn't need it: an
endpoint there hears only its partition's notices already. `isik.E014` refuses an `EndpointViewSet` or
`DeliveryViewSet` scoped by an `owner_field` that isn't `ENDPOINT_OWNER_FIELD`, and `isik.W008` warns of an
endpoint model keyed to the user model while it's unset - an owner key added to the model, and never to the
setting. A key that isn't ownership (who registered it, say) is said so with a reason:
`ENDPOINTS_SHARED=SharedEndpoints(reason=...)`, from `isik.django.apps.notifications.exemptions`.

```http
POST /your/hook HTTP/1.1
Content-Type: application/json
Idempotency-Key: 6f1c...            (the delivery's id - the same on every attempt)
X-Acme-Signature: t=1761600000,v1=5d2a...[,v1=<by the previous secret>]

{"id": "6f1c...", "version": 1, "kind": "parcel_flagged", "variant": "lost", "occurred_at": "...",
 "subject": {"label": "shop.Parcel", "id": "42", "partition": null},
 "data": {...snapshot...}, "previous": null}
```

**Signing.** `v1` is the hex HMAC-SHA256, by the endpoint's secret, of `"<t>.<raw body>"`. While a
secret is being rotated out (`secret_previous` set), a second `v1=` signs with it. A receiver checks
each `v1=` against its secret and accepts the request if any matches. **Don't parse the header into a
dict** - that keeps one `v1` and refuses half of the deliveries during a rotation. Check `t` against
your clock to refuse old replays.

**The header's name** is `X-<PROJECT_NAME>-Signature`, or `SIGNATURE["header"]` outright. `PROJECT_NAME`
is needed only when some kind is sent by webhook, and must be an HTTP token. It's a wire contract every
receiver is built against, not a label: never derive it from a display or branding name that can change.

**Receivers dedupe on `Idempotency-Key`.** A webhook is delivered at least once - see the README.

**Versions.** `version` is the webhook version the body is shaped as - one number for every kind's data,
from `isik.django.apps.notifications.versions`. Version 1 is a project's shape before any change. Changing
a kind's data raises it, declared beside the kinds with a step down for each kind it changes - a function
turning that kind's data in the new version's shape into the one before's:

```python
webhook_change(
    2,
    note=_("parcel_flagged: status is {code, label}, and was a string"),
    down={PARCEL_FLAGGED: lambda data, variant: {**data, "status": data["status"]["code"]}},
)
```

Each endpoint keeps the version it's on (`webhook_version`) until its owner moves it; a new one starts on the
current version, the highest declared. A delivery is made at its endpoint's version and sent at it on every
attempt, so a retry never changes shape under one `Idempotency-Key`: its `data`, and its `previous`, are
stepped down through each change above that version, newest first. A kind a change doesn't name passes
through it, and `variant` is never changed - a step is told it, to step each variant its own way.
`isik.E014` refuses a version declared twice, version 1 declared, a kept version missing, a change naming no
kind or one nobody declared, and a step that isn't a function.

`retire_webhook_versions(below=N)` retires the versions under N: an endpoint can't be moved to one, a
delivery made at one isn't sent, and their changes may be deleted. Move the endpoints still on one first, in a
data migration of the project's:

```python
operations = [migrations.RunPython(raise_endpoint_versions(3), migrations.RunPython.noop)]
```

An endpoint and a delivery written before versions were - and any row written without one - are on 1.

**Where a webhook may go.** An endpoint is a URL someone gives, so by default a webhook only ever reaches
a **public** address: loopback, private, link-local and every other non-global address is refused -
your database's host, a cloud metadata service (169.254.169.254, 100.100.100.200), the workers' own
network. The address is checked where it's connected to - the host is resolved once, that address
checked and connected to, so a name that resolves somewhere public when checked and somewhere private a
moment later gets nowhere. Redirects aren't followed, the environment's proxy settings aren't used, and
only http and https URLs are accepted.

A refused endpoint fails for good, its reason naming what kind of address it was - never the address,
which would map your network for whoever registers endpoints; the operator's log has it.
`ALLOW_PRIVATE_TARGETS` opens it up: `True`, or the networks a webhook may reach (`["10.1.0.0/16"]`) -
for an internal receiver, or development. `WEBHOOK_PROXY` sends them out through an egress proxy; then
isik can check only the address it resolves itself, since the proxy resolves again, so the proxy has to
keep its own egress to what it should reach.

**How much it waits.** A response is read up to `MAX_RESPONSE_BYTES`, and the whole answer has
`ENDPOINT_TIMEOUT` seconds - an endpoint sending a body without end, or a byte at a time, holds a worker
no longer than that.

**What's tried again:** the statuses in `RETRYABLE_STATUSES` - 5xx, 408, 425 and 429 by default - a
timeout, and a refused connection. Any other status is the receiver refusing the request itself, and the
delivery is abandoned. An endpoint that's gone, inactive or parked abandons its deliveries unsent.

**Parking.** `DISABLE_AFTER` failures in a row park an endpoint - nothing is sent to it until
`endpoint.unpark()`, which also clears its count - and send the `endpoint_parked` signal
(`isik.django.apps.notifications.signals`), once, with `endpoint`, so you can tell its owners with a kind
of your own. A success clears the count.

**A kind that stops going to webhooks.** An endpoint subscribes only to a kind sent on webhook: a subscription
(`EndpointKind`) to a kind whose webhook policy is `Policy.NEVER` - or names none - is refused when it's written,
by the database (`check_violation`, `<model>: the kind is not sent on webhook.`) and by `EndpointViewSet`, which
refuses it with `kind_not_sent_on_webhook`: `<kind> isn't sent to webhooks.` The database's guard fails closed on purpose: a policy row whose `channels`
has no `webhook` key counts as not sent on webhook. A kind's policies name every channel, so a mirrored row always
has it - but should one ever lack it, an endpoint is refused rather than quietly taken.

A kind can still move to `Policy.NEVER` on webhook after endpoints subscribed - its declaration changes, and the
mirror writes it after the next `migrate`. Their subscriptions are kept, inert: fan-out sends nothing on them, and
when the kind moves back off `never` they send again, as they were. Nothing deletes them - that's the operator's
choice, or the endpoint's owner's. They show:

- in `manage.py notices`, which lists each kind whose policy leaves subscriptions inert, with the endpoints';
- in each endpoint `EndpointViewSet` shows, as `inert_kinds` - `[{"kind", "label", "variant"}]`, one per inert
  subscription - so a page can say "<label>: no longer sent" without asking again;
- to an endpoint writing its kinds again with an inert one among them, refused with
  `kind_inert_on_webhook`: `<kind> isn't sent on webhook any more; this endpoint's subscription to it is kept but
  inert - delete it, or wait for the kind to be sent again.` A kind the endpoint doesn't hold yet is
  refused with `kind_not_sent_on_webhook`, as any new one - each code in the endpoint's 400 beside its
  `kind`, with isik's `exception_handler`. A project's own permissions on the endpoint answer first: a 403
  there comes before either.

When the mirror's transaction commits a kind moving to `never` on webhook, `endpoint_kinds_withdrawn` is sent -
`sender` the kind policy model, `kind` its name, `endpoint_ids` the ids of the endpoints subscribed to it, as
text - and `endpoint_kinds_restored`, the same, when it moves back. Each is sent once a move, and never for a
kind no endpoint subscribes to. As with `endpoint_parked`, isik doesn't know who owns an endpoint: tell the
owners from the signal, with a kind of your own - the endpoint's owner should hear of it, and the operators may
mute theirs:

```python
@receiver(endpoint_kinds_withdrawn)
def tell_owners(sender, kind, endpoint_ids, **kwargs):
    for endpoint in Endpoint.objects.filter(pk__in=endpoint_ids):
        raise_notice(WEBHOOK_KIND_WITHDRAWN, subject=endpoint, snapshot={"kind": kind})
```

**Secrets.** `Endpoint.secret` is a plain field on the base; override it (and `secret_previous`) with an
encrypted field of your own.

## push

`pip install isik[push]`, then add `Channel.PUSH` to `CHANNELS`. Each active device of each user a notice
reaches gets a delivery of its own, sent straight to its platform's service - APNs for an iOS token, FCM for a
Firebase one, both over HTTP/2, and the browser's own push service for a web push subscription. No middleman,
no SDK: the extra is `httpx[http2]` and `pyjwt[crypto]`.

```python
ISIK = {
    "DJANGO": {
        "NOTIFICATIONS": {
            "CHANNELS": (Channel.INBOX, Channel.EMAIL, Channel.PUSH),
            "PUSH": {
                "APNS": {"TEAM_ID": "...", "KEY_ID": "...", "KEY": os.environ["APNS_KEY"], "TOPIC": "com.acme.app"},
                "FCM": {"CREDENTIALS": json.loads(os.environ["FCM_SERVICE_ACCOUNT"])},
                "WEB": {"VAPID_KEY": os.environ["VAPID_KEY"], "SUBJECT": "mailto:push@acme.example"},
            },
        },
    },
}
```

Any of the three. `KEY` is the `.p8` key's PEM; `TOPIC` the app's bundle id, which a device's own
`app_id` overrides. That one key signs for both environments - a team-scoped key. A topic-specific key is Apple's for
one environment, so `KEYS` gives each environment its own, and each push is signed with its device's
environment's key:

```python
"APNS": {
    "TEAM_ID": "...",
    "TOPIC": "com.acme.app",
    "KEYS": {
        "production": {"KEY_ID": "...", "KEY": os.environ["APNS_KEY"]},
        "sandbox": {"KEY_ID": "...", "KEY": os.environ["APNS_SANDBOX_KEY"]},
    },
},
```

A push to a device whose environment `KEYS` holds no key for fails for good, and the device stays active. `CREDENTIALS` is the Firebase service account's JSON (parsed, or as a string), its
project named by `project_id` unless `PROJECT_ID` says otherwise. `VAPID_KEY` is a P-256 private key's PEM
(`openssl ecparam -name prime256v1 -genkey | openssl pkcs8 -topk8 -nocrypt`), and `SUBJECT` a `mailto:` or
`https:` URL a push service can reach you at. A kind sent on push with none set, or a `VAPID_KEY` that isn't a
P-256 key, or `KEYS` beside `KEY_ID` or `KEY`, is refused at startup.

**Devices.** `Device` (in the audience app, swappable as `"DEVICE_MODEL"`) is one app
install: `platform` (`apns`, `fcm` or `web`), `token`, `environment` (`production`, or `sandbox` for a development
build's APNs token - the two hosts refuse each other's), `app_id`, `p256dh` and `auth` (a browser's), `is_active`
and `last_seen_at`. A token
is unique on its platform: `register_device(user, platform, token, environment=..., app_id=...)` makes the
device, or - registered before, by anyone - moves it to `user` and wakes it, since whoever registers a token
is signed in on that phone now. Call it whenever the app starts or its token changes, or route
[`DeviceViewSet`](rest.md#deviceviewset). `forget_devices(user)` forgets them all - at a sign-out
everywhere, say. A user with no device gets no push; the inbox is the record.

**A browser.** Its push subscription is a device: `platform="web"`, its `endpoint` as the `token`, and its
`keys.p256dh` and `keys.auth` - what `subscription.toJSON()` gives - registered with
`register_device(user, Platform.WEB, endpoint, p256dh=..., auth=...)` or the viewset. A subscription that isn't
one - an endpoint that isn't https, keys that aren't a P-256 point and a 16-byte secret - is refused
(`DeviceRefused`), and the database holds a web device to its keys. The browser subscribes with
`applicationServerKey` set to `vapid_public_key()` (in `channels.push`), the VAPID key's public half.

A web push is the JSON `{title, body, data, tag, badge}` - `tag` the collapse id, `badge` the unread count -
encrypted to the subscription's keys (RFC 8291, `aes128gcm`), afresh each time, and signed with the VAPID key
(RFC 8292) for the push service's origin, kept until the last hour of its twelve. Its `TTL` is the kind's, else
four weeks, the most push services keep one; `Topic` collapses it as the kind says; `Urgency` is `high`. The
project's service worker shows it - isik sends, the page decides how it looks. The endpoint is a URL a user
gave, so a web push goes out as a webhook does: only to a public address, unless `ALLOW_PRIVATE_TARGETS` says
otherwise, never redirected, through `WEBHOOK_PROXY` when it's set.

**What a push says.** The kind's `title`, else its `label`, over its `message` - in the recipient's language
(`RECIPIENT_LANGUAGE`). Its data, for the app to open the right screen: `notice`, `kind`, `variant`,
`subject_label` and `subject_id`, each as text. The kind's `push=PushContent(...)` says the rest
([kinds.md](kinds.md#a-kinds-push)): `private=True` for the label alone, `data=` for snapshot fields beside
those - each with its reason - `collapse=`, `ttl=` and `badge=True`, the user's unread inbox count.

**A dead token.** APNs answering 410, `BadDeviceToken`, `DeviceTokenNotForTopic` or `Unregistered`, or FCM
`UNREGISTERED` or an `INVALID_ARGUMENT` on the token, or a browser's push service answering 404 or 410,
deactivates the device: its delivery is abandoned,
and it gets no more until the app registers it again. Nothing else deactivates one - a refusal of isik's
credentials (`InvalidProviderToken`, `SENDER_ID_MISMATCH`, Google refusing the service account, a push
service answering 401 or 403 to the VAPID token) is
permanent for the delivery and leaves every device be, since it's yours to fix, not the phone's. An expired
token, isik's own, is made again on the next try. A busy service (`RETRYABLE_STATUSES`) is tried again.

**Credentials kept.** One HTTP/2 client a worker - APNs wants its connection reused - and one token per
service: APNs's provider token for 50 minutes (Apple refuses one older than an hour, or made afresh more
often than every twenty minutes), FCM's access token until five minutes before Google says it expires. A
push takes `ENDPOINT_TIMEOUT` at most. Its attempt records the request without its credentials, and its
`apns-id` is the delivery's, so a support question finds it.

## Your own

```python
from isik.django.apps.notifications.channels import Channel, Outcome, Target, register_channel

class SmsChannel(Channel):
    def targets(self, notice, kind, users):
        return [Target(f"sms:{user.pk}", SmsDelivery, {"phone": user.phone}) for user in users if user.phone]

    def send(self, delivery):
        ...
        return Outcome(succeeded=True)   # or Outcome(succeeded=False, permanent=True, error="...")

SMS = register_channel("sms", SmsChannel)   # or its dotted path - SMS is its ChannelName
```

Add `SMS` to `CHANNELS`, and to each kind's `channels` with its policy there - the `ChannelName`
`register_channel()` returned, as isik's own are `Channel.EMAIL` and the rest. `chosen_by_people` says whether
a person chooses whether they get a kind on it - True by default; False for one like a webhook, which takes
`Policy.MANDATORY` or `Policy.NEVER` alone. `targets()` is given the users the kind's policy on the channel
chose, and runs inside the partition; each `Target` names its key (unique per
notice) and its child row. Raising from `send()` counts as a failure to try again. `attempted(delivery,
outcome)` runs after each attempt, and `unretriable(delivery)` says why a delivery can't be retried by
hand, or None.
