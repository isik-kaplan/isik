# Kinds

A kind is one thing worth telling someone: `invoice_voided`, `membership_removed`. It's declared in code,
and the declaration is the source of truth - after every `migrate`, each declared kind's
`NoticeKindPolicy` row is written or brought up to date (a `post_migrate` handler, never a data
migration, so your migrations stay what `makemigrations` writes).

A kind's channels and their policies are read off that row everywhere - by the fan-out deciding what to send,
the preferences and subscription endpoints, and the database's own guards - so a change to them takes effect at
the `migrate` that mirrors it, together, not when new code starts. The row decides whether a notice goes out on
each channel and under which policy; the declaration in code still decides who it's for and across which
partitions - its audience and its scope, which no row can hold. A worker that runs new code before `migrate`
does keeps sending as the row says until then. A new kind arrives at `migrate` the same way: a notice of it can't
be written before its row exists.

## The vocabulary: `declare_kind()`

Every kind a project has is declared in one place - a module someone reviews - and its name is then handed
around as the object, never retyped as a string:

```python
# notices.py
PARCEL_FLAGGED = declare_kind("parcel_flagged", variants=("lost", "damaged"))
REMINDER = declare_kind(
    "reminder",
    variants=("daily", "weekly"),
    audience=Subscribers,
    channels=dict.fromkeys((Channel.INBOX, Channel.EMAIL), Policy.DEFAULT_OFF) | {Channel.WEBHOOK: Policy.NEVER},
)
```

`declare_kind()` returns a `KindName` - a string, so anything storing it stores the name - carrying the
variants it declares. A kind written by a trigger gets its behavior from `notifies()`, given that name; one
the application raises gets it right there, from `audience` and `channels`. `isik.E014` holds the two steps
to each other: a declared kind nothing writes, a `notifies()` writing other variants than its declaration
names, or a name declared twice, is refused. A one-file project may give `notifies()` a bare name instead,
declaring the kind there and then - unless `REQUIRE_DECLARED_KINDS` is on, which refuses one.

An audience taking no arguments is given as its class - `audience=Subscribers` - and one that needs them
as an instance, `Field("owner")`; a class that needs arguments fails at import, naming them.

## What a person reads: labels and messages

A client built from the API alone knows nothing of your kinds, so each says what it is, lazy-translated
and sent in the request's language:

```python
PARCEL_FLAGGED = declare_kind(
    "parcel_flagged",
    variants=("lost", "damaged"),
    label=_("Parcel problems"),                              # what the preference is called
    description=_("When a parcel you sent is lost or damaged."),
    title=_("A parcel was flagged"),
    message=_("Your parcel %(tracking)s was reported %(status)s."),
)
```

`title` and `message` are what an inbox item reads as: a `%`-format over the notice's snapshot, or a
callable given it and the item's variant - `message=lambda data, variant: ...`, one sentence per variant -
rendered when the item is read - so a client shows a sentence with no switch per kind.
An item whose snapshot lacks what the text names - older than the text - reads as no message rather than
failing. `notifies()` given a bare name takes the same four.

`isik.E016` (`Check.LABELS`) reports a kind with no `label`, and an inbox kind with no `message`; set its
severity, or turn it off, in `ISIK["DJANGO"]["CHECKS"]` like any other.

**Run `makemessages` after declaring text, and clear the fuzzy entries it writes.** For a new string it
guesses a translation from a similar existing one and marks it `#, fuzzy` - another sentence's meaning,
which a catalog compiled without refusing fuzzies would show your users. Translate each new entry yourself,
and have your catalog check refuse a fuzzy one.

## Trigger-sourced: `notifies()`

On the model the kind watches:

```python
@notifies(
    PARCEL_FLAGGED,
    on=pgtrigger.Insert | pgtrigger.Update,             # required - Insert, Update, Delete, or several
    condition=None,                                      # a pgtrigger condition, the trigger's WHEN
    variants={"lost": pgtrigger.Q(new__status="lost"), "damaged": pgtrigger.Q(new__status="damaged")},
    snapshot=["status", "sender"],                       # the only columns the notice carries
    previous=False,                                      # True: the same columns as they were, on an update
    audience=Field("sender"),
    channels={                                           # required - every channel CHANNELS turns on
        Channel.INBOX: Policy.DEFAULT_OFF,
        Channel.EMAIL: Policy.DEFAULT_OFF,
        Channel.WEBHOOK: Policy.MANDATORY,
    },
    scope=Scope.SINGLE_PARTITION,                        # default
    partition=None,                                      # a resolver - see partitions.md
    sensitive=None,                                      # {field: SensitiveSnapshotField(reason=...)}
)
class Parcel(BaseModel):
    ...
```

It registers an AFTER row trigger, `notify_<kind>`, that inserts the notice. Run `makemigrations` - the
trigger is in your app's migration, like any pgtrigger trigger.

- **`on` has no default.** A kind writing a notice on every save of its row is a choice to make, not one
  to fall into.
- **`channels` names every channel `CHANNELS` turns on**, each with its policy - but one
  `CHANNEL_DEFAULTS` or `CHANNEL_FORCED` speaks for (see
  [the policy on each channel](#the-policy-on-each-channel)).
- **`snapshot` is an allow-list, and it's required to say what leaves the row.** A column it doesn't
  name never reaches the ledger - a secret column on the model stays where it is. The notice's
  `snapshot` holds each named field's column (a foreign key's id under the field's name).
- **A snapshot field that looks secret** - its name says password, secret or token - is warned about
  (`isik.W005`), the snapshot being copied into the ledger and every channel. Carry one only with a
  reason, one field at a time: `sensitive={"api_key_last4": SensitiveSnapshotField(reason="...")}`, an
  exemption listed by `manage.py exemptions` like any other.
- **`condition`** decides whether the trigger runs at all. Leave the database-kept `updated_at` and
  `version` out of it - use isik's `AnyChange` and its siblings (`isik.django.apps.common.db.conditions`),
  which `isik.E013` holds every condition to.
- **`variants`** - one notice per variant whose own condition holds (`None` for always). A kind without
  variants writes one notice with no variant. Subscriptions, endpoints and inbox filters can then name
  one variant, or none for every one.
- The notice carries the change's pghistory context (`pgh_context`), the same one its event rows carry.
- A **retired** kind's trigger writes nothing.

## The policy on each channel

Every kind states a policy for every channel `CHANNELS` turns on - nothing about what a kind does on a channel is
left unsaid. Its `channels` maps each channel to the `Policy` it's sent there under, and may leave out only a
channel the deployment's settings speak for
([`CHANNEL_DEFAULTS` and `CHANNEL_FORCED`](#the-deployments-say-channel_defaults-and-channel_forced)):

| policy | on that channel |
|---|---|
| `Policy.MANDATORY` | everyone its audience names, whatever their subscriptions say |
| `Policy.DEFAULT_ON` | everyone its audience names, but those turning it off |
| `Policy.DEFAULT_OFF` | only those its audience names who turn it on |
| `Policy.NEVER` | no one - the kind never goes out on it |

So one kind is mandatory by email and a person's choice in the inbox, and a kind meant for people alone
says so for the webhook:

```python
channels={Channel.EMAIL: Policy.MANDATORY, Channel.INBOX: Policy.DEFAULT_ON, Channel.WEBHOOK: Policy.NEVER}
# one policy on several channels, every channel still named:
channels=dict.fromkeys((Channel.INBOX, Channel.EMAIL), Policy.MANDATORY) | {Channel.WEBHOOK: Policy.NEVER}
```

Each key is a `ChannelName`: isik's own as `Channel.INBOX`, `Channel.EMAIL`, `Channel.WEBHOOK` and
`Channel.PUSH` (from `isik.django.apps.notifications.channels`), a project's own as `register_channel()`
returned it - so a misspelt channel is a name your editor and linter catch, and `isik.E014` names a key
written as plain text.

Every channel is named, `Policy.NEVER` included - by the kind, or by the deployment's settings: what a kind
does on each channel is read in its declaration and those settings, a webhook's among them, and a channel added
to `CHANNELS` later is decided for each kind before startup passes - `isik.E014` names every kind that leaves
it unnamed where no setting names it. A channel no person chooses on - a
webhook, whose endpoints choose their kinds - takes `Policy.MANDATORY` or `Policy.NEVER`; a channel says
which it is with `chosen_by_people` (see [your own channel](channels.md#your-own)). An endpoint
asking for a kind whose webhook policy is `Policy.NEVER` is refused.

### The deployment's say: `CHANNEL_DEFAULTS` and `CHANNEL_FORCED`

Two settings put a channel's policy in one place, for every kind, rather than in each:

```python
ISIK = {"DJANGO": {"NOTIFICATIONS": {
    "CHANNEL_DEFAULTS": {Channel.PUSH: Policy.NEVER},     # a kind may leave push out, and isn't sent by push
    "CHANNEL_FORCED": {Channel.WEBHOOK: Policy.NEVER},    # no kind is sent on webhook here
}}}
```

- **A kind may leave out a channel either names**, and is sent there under the setting's policy. One leaving
  out a channel neither names is refused, as ever.
- **`CHANNEL_DEFAULTS` is a default**: a kind naming the channel is sent there under its own policy.
- **`CHANNEL_FORCED` is the only policy there**: a kind naming the channel with another one is refused at
  startup (`isik.E014`), naming the kind, the channel and both policies - change the kind, or leave the
  channel out of it. Naming it with the forced policy is fine.
- A channel in both is refused - its default would never be read. Each policy is held to what a kind's is:
  `Policy.DEFAULT_ON` or `Policy.DEFAULT_OFF` on webhook is refused, and so is a channel `CHANNELS` doesn't
  turn on.
- A recorded kind is outside both: isik decides its channels - mandatory, on email alone, the record of an
  email its caller sent - so no setting can disagree with them.

The kind's policies - its own and the deployment's - are what its policy row mirrors, so they arrive at the
next `migrate` like any change to a kind's channels, everywhere at once. `manage.py notices` shows, for each
kind, which channels the settings set (`set_by`) - so a default deciding a channel for a kind written before
the channel was turned on is in plain sight - and before that `migrate`, what it changes:

```
parcel_flagged on webhook: mandatory now, never after the next migrate - 3 endpoints' subscriptions to it go inert
```

Forcing a channel to `Policy.NEVER` in a running deployment withdraws it: endpoints' subscriptions to every kind
it moves go inert, and `endpoint_kinds_withdrawn` is sent for each (see
[a kind that stops going to webhooks](channels.md#webhook)). Run `notices` before migrating it in, and tell
the endpoints' owners.

These settings decide what's sent on a channel - not who receives it. A webhook goes to every endpoint
subscribed to the kind (each owner's, with `ENDPOINT_OWNER_FIELD`), whatever the kind's audience; a policy
can't say "only these recipients get webhooks".

### Staff's say: `admin_may_set`

A kind may let staff change its policy on a channel, within the policies it lists:

```python
@notifies(
    "comment_added",
    audience=Owners,
    channels={Channel.INBOX: Policy.DEFAULT_ON, Channel.EMAIL: Policy.DEFAULT_OFF, Channel.PUSH: Policy.NEVER},
    admin_may_set={Channel.PUSH: [Policy.MANDATORY, Policy.DEFAULT_ON, Policy.DEFAULT_OFF, Policy.NEVER]},
    on=pgtrigger.Insert,
)
```

- **A channel it leaves out is locked**: staff can't change a security or legal kind unless its declaration
  says so. So is a channel `CHANNELS` doesn't turn on - a kind listing push stays valid where push is off, and
  takes staff's stored choice once it's turned on - and one `CHANNEL_FORCED` forces.
- `allowed_policies(kind, channel)` (`isik.django.apps.notifications.sync`) - the policies staff may pick there,
  the declared one always among them, in `Policy`'s order; none for a locked channel. A page draws its choices
  from it, and "back to default" from the declared policy beside the row's `admin_channels`.
- `set_channel_policy(kind, channel, policy)` stores staff's choice in the row's `admin_channels` and writes
  the policy in effect to its `channels`, in one write; `clear_channel_policy(kind, channel)` goes back to the
  declared policy. `kind` is a name or its row. A locked channel is refused with `ValidationError` code
  `channel_locked`, a policy it doesn't list with `policy_not_allowed`. Permission and history are the
  project's.
- **`channels` is always the policy in effect** - the declaration's, with each of staff's choices it allows -
  so fan-out, the triggers, the subscription checks and what a person is shown as changeable all follow it, and
  `migrate` keeps it: its mirror writes the declaration with the choices again.
- A choice the declaration no longer allows stays stored and is ignored - the declared policy applies - until
  it allows it again.
- People's subscriptions stay stored whatever staff choose: a channel set to mandatory or never leaves them
  unread, and they count again when it's set back.
- A move on webhook from never or to it sends `endpoint_kinds_restored` or `endpoint_kinds_withdrawn`, once the
  change commits, as a migrate does.
- `manage.py notices` shows each kind's `admin_may_set` and what staff set (`set_by_staff`).

### A partition's say: narrowings

A partition - an organization, say - may lower a kind's policy on a channel for everyone in it, below what the
kind and staff set. A narrowing is a row of the kind narrowing model (`ISIK_NOTIFICATIONS_KIND_NARROWING_MODEL`,
`AbstractKindNarrowing` in `isik.django.apps.notifications.audience.bases`; isik's is `KindNarrowing`): a kind,
a channel, and `default_on`, `default_off` or `never`. It lives beside the subscriptions, in each partition, and
every reader names its table unqualified, so the narrowing that applies is the partition's the connection is in.

- **It only lowers**, on `default_on` > `default_off` > `never`: a channel where the kind is `default_on` or
  `default_off` takes the narrowing where it's lower. A mandatory or never channel is left as it is, so a kind
  the platform makes mandatory stays mandatory in every partition. A narrowing above the kind's policy stays,
  and applies once the kind is raised to it.
- `narrow(kind, channel, policy)` (`isik.django.apps.notifications.audience.helpers`) sets one, replacing the
  one before; deleting the row lifts it. It refuses a channel the kind leaves no choice on
  (`ChannelNotNarrowed`, code `channel_not_narrowed`) and a policy above the kind's there (`NarrowingRaises`,
  `narrowing_raises`). `kind` is a name, a kind or its row.
- `narrowings()` (`isik.django.apps.notifications.narrowing`) reads the partition's narrowings, and
  `effective_channels(kind_id, channels, narrowings())` is a kind's `channels` as they apply there. The fan-out (inside
  each recipient's partition, so a cross-partition kind is narrowed by each one's own), the preferences, a
  subscription or endpoint kind being written, the endpoints' `inert_kinds` and `VariantGuard`'s trigger all
  read the policies this way.
- People's subscriptions stay stored whatever a partition narrows, as with staff's choices: they count again
  once it's lifted.

## Application-sourced: `raise_notice()`

For something no row change shows - a password reset, a reminder - declared with its audience and channels
(`REMINDER` above):

```python
raise_notice(REMINDER, variant="daily", subject=invoice, snapshot={"due": "2026-11-01"}, partition=None)
```

`raise_notice()` writes the notice in the current transaction, so it's written only if that commits.
It refuses a kind that isn't application-sourced, a variant the kind doesn't declare, and a retired
kind.

## Recorded: `record_email()`

For an email that has to go out now, sent its own way - a password reset, a sign-in code, allauth's
mail - and that the ledger only records, so "did it go out" has one answer for every email. Nothing of
it is queued, retried or rendered by isik.

```python
from isik.django.apps.notifications.kinds import Source, declare_kind
from isik.django.apps.notifications.pipeline import record_email

PASSWORD_RESET = declare_kind("password_reset", source=Source.RECORDED)

record_email(
    PASSWORD_RESET,
    address=email,
    send=lambda: send_mail(subject, text, sender, [email], connection=connection),
    user=user,           # optional: who it went to
    about=None,          # optional: the row it's about - never the email's Subject:
    partition=None,      # where `user` lives, in a partitioned project
)
```

A recorded kind is mandatory, sent on email alone and has no audience - `declare_kind()` refuses any of
those. `raise_notice()` refuses it, a delivery of it is never retried by hand, and no template is
checked for it.

**A sender that retries** - a Celery task with `autoretry_for`, say - passes `key=`, the same on every
try (the task's `request.id` is): each try adds its attempt to the one delivery, which ends sent or
abandoned by the last, instead of recording an email per try. Between a failed try and the next, it reads
abandoned - nothing of isik's will try it again.

**`send()` comes first, and nothing after it can stop the email.** Only what `send()` raises is raised,
once it's recorded. A kind that isn't a declared recorded one, a variant it doesn't declare, a retired
kind, a ledger that can't be written - each is logged, and the email goes out unrecorded: account
recovery never depends on the ledger. Test the call sites so a mistake there doesn't hide in the logs.

The record - a notice already fanned out, an email delivery sent or abandoned, its attempt per
`RECORD_ATTEMPTS` with `triggered_by="record_email"` - is written after `send()`, never before, so no
worker ever finds it waiting and sends it again. A process killed mid-`send()` leaves no record. The
attempt keeps where the email went (`{"to": address}`), never the message - no reset link is kept.

## Retiring a kind

Nothing is deleted: notices outlive their kind. `manage.py notices --retire <kind>` sets the policy
row's `status` to `retired` - once, never undone; when is in the row's history (isik's policy model is
tracked; track one of your own the same way) - and the trigger then writes nothing, `raise_notice()` refuses it, and `isik.W004`
reports a kind still declared after it was retired, so its declaration gets removed. A policy row no
longer declared is listed by `manage.py notices`.

## A kind with no policy row

A trigger writes a notice only while its kind's policy row is there and not retired - so a data migration
writing a watched row, before the ledger's tables exist or the mirror has written the row (it does, after
`migrate`), writes no notice and fails nothing: a migration isn't something that happened. Needing no
dependency on the ledger, such a migration runs in any order. Because a missing row is otherwise silent,
`isik.W009` reports a declared kind the database has none for - shown once by the `migrate` that writes it.

## A kind's push

What a kind's push carries, on the [push channel](channels.md#push), is its `push=PushContent(...)` - on
`notifies()` for a trigger-sourced kind, on `declare_kind()` for an application one:

```python
from isik.django.apps.notifications.kinds import PushContent, PushDataField

@notifies(
    INVOICE_VOIDED,
    ...,
    push=PushContent(
        data={"number": PushDataField(reason="the app opens the invoice by its number, which names no one")},
        collapse="subject",
        ttl=timedelta(hours=6),
    ),
)
```

- `private=True` - its label alone, as the title: nothing of the notice reaches a lock screen, or Apple's or
  Google's servers, beyond what kind of thing happened.
- `data` - snapshot fields the app gets beside the notice's kind, variant and subject, each with a
  `PushDataField(reason=...)`: what's in a push leaves the project. A field the snapshot doesn't carry is
  refused at startup.
- `collapse` - `"kind"` or `"subject"`: a later push of the kind (about the same subject) replaces one not
  yet seen, rather than stacking.
- `ttl` - how long the service keeps trying a phone that's off; None leaves it to the service.
- `badge=True` - the app's badge, set to the user's unread inbox items.

**Push turned on by deployment.** A kind's channels name only channels `CHANNELS` turns on, so a
kind sent by push where push is on names it with its policy there, and the rest of the time leaves it out -
and a kind never sent by push leaves it out always, with `CHANNEL_DEFAULTS = {Channel.PUSH: Policy.NEVER}` set
where push is on:

```python
from isik.django.apps.notifications import conf

PUSH = {Channel.PUSH: Policy.DEFAULT_ON} if Channel.PUSH in conf.setting("CHANNELS") else {}

@notifies(
    TOKEN_CREATED,
    ...,
    channels={Channel.INBOX: Policy.DEFAULT_ON, Channel.EMAIL: Policy.NEVER, Channel.WEBHOOK: Policy.NEVER, **PUSH},
    push=PushContent(private=True),
)
```

## What the checks refuse

`isik.E014`, at startup:

- a kind declared twice
- a kind's `channels` other than `{ChannelName: Policy}` - a key written as plain text, or a policy that
  isn't a `Policy`
- a channel `CHANNELS` turns on that a kind's `channels` leaves unnamed and neither `CHANNEL_DEFAULTS` nor
  `CHANNEL_FORCED` names, and a channel it names that `CHANNELS` leaves off
- a kind naming a channel `CHANNEL_FORCED` names, with another policy
- a kind's `admin_may_set` other than `{ChannelName: [Policy, ...]}`, and `Policy.DEFAULT_ON` or
  `Policy.DEFAULT_OFF` in it on a turned-on channel no person chooses on; a channel staff may send it on needs
  what it's sent with there - its email templates, its inbox message, push credentials - as a declared one does
- `CHANNEL_DEFAULTS` or `CHANNEL_FORCED` other than `{ChannelName: Policy}` over channels `CHANNELS` turns on,
  a policy there a kind couldn't have, and a channel in both
- `Policy.DEFAULT_ON` or `Policy.DEFAULT_OFF` on a channel no person chooses on - a webhook's
- a single-partition kind whose audience spans partitions; a cross-partition one with no partitions
- two different audiences annotating the user row under one name (see
  [`could_include()`](audiences.md#who-could-ever-get-a-kind-could_include))
- a channel `CHANNELS` turns on that can't be loaded - a broken `notifications` extra, say - found at
  startup rather than by the first fan-out, which would set every notice aside
- a kind declared on a ledger model or a pghistory event model - a loop, or a copy of what pghistory wrote
- a snapshot field the model has no column for, or an audience reading a field the snapshot doesn't carry
- a reason given for a snapshot field the snapshot doesn't carry
- a partition resolver that doesn't fit the model, or none at all once partitions are configured
- an email kind without its templates, while one of isik's senders sends the email
- a trigger-sourced kind with no trigger registered
- a push carrying a field the snapshot doesn't, or a kind sent on push with no `PUSH` credentials
