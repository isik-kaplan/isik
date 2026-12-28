# REST views

`isik.django.apps.notifications.drf` - six viewsets to route, or ignore. Each is held to isik's write
guards (an `Idempotency-Key`, and `If-Match` on a write to one object), with the exemptions its own
writes earn, so `ATOMIC_REQUESTS` and an idempotency claims app are needed, as for any isik viewset.

```python
router.register("notifications/kinds", NoticeKindViewSet, basename="notice-kind")
router.register("notifications/inbox", InboxViewSet, basename="inbox")
router.register("notifications/subscriptions", SubscriptionViewSet, basename="subscription")
router.register("notifications/endpoints", MyEndpointViewSet, basename="endpoint")
router.register("notifications/deliveries", MyDeliveryViewSet, basename="delivery")
router.register("notifications/narrowings", MyKindNarrowingViewSet, basename="narrowing")
```

## `NoticeKindViewSet`

Every kind a person may get - the mandatory ones too - so a client renders the preferences from it alone.

| route | |
|---|---|
| `GET /` | the kinds: `{kind, label, description, variants, in_audience, channels}` |
| `GET /{kind}/` | one |

`channels` is `{channel: {policy, may_change, enabled, enabled_variants, forced, forced_enabled,
forced_variants, forced_reason}}` - every channel the kind is declared on, in `CHANNELS`' order, a `never`
one too, so a client shows it as not available for the kind. `label` and `description` are in the
request's language. On each channel, `enabled` is what the caller gets of the kind there now, every variant -
a force, else their own choice, else the policy, the very answer the fan-out gives - and `enabled_variants`
the same per variant; `forced_enabled` what staff forced it to, or null. `may_change` is true where the
policy is `default_on` or `default_off` and staff haven't forced it for the caller (every variant);
`forced_variants` names the variants forced one by one, and `forced_reason` is there when the force's
source shows it. A client draws the preferences from these alone, with no policy logic of its own - one
switch per kind, say, on where every changeable channel is on, off where none is and mixed between, setting
every channel at once with a subscription naming none. One function answers these for every view, so the
kinds and the subscriptions can't disagree.

`in_audience` is whether the caller could ever get the kind - its audience's
[`could_include()`](audiences.md#who-could-ever-get-a-kind-could_include): `false` where it's sent to people
they aren't among, so a client hides the row or says why it's locked; `null` where that can't be told.

Which kinds a caller sees is `KINDS_VISIBLE(request)` - every active kind by default - and which fields
are published is `NOTICE_KIND_FIELDS`, every one by default (name the rest to leave out `channels`, say).

## `InboxViewSet`

The caller's own items, newest first, each with its `title` and `message` rendered in the request's
language (see [labels and messages](kinds.md#what-a-person-reads-labels-and-messages)).

| route | |
|---|---|
| `GET /` | the inbox; `?unread=true` for what's unread |
| `GET /{id}/` | one item |
| `POST /{id}/read/` | marks it read - no key or `If-Match` needed |
| `POST /read-all/` | marks every item read: `{"marked": n}` |

## `SubscriptionViewSet`

The caller's own subscriptions.

| route | |
|---|---|
| `GET /` | them - a forced one with `forced: true`, `forced_enabled` what it's forced to (`enabled` stays the caller's own choice), and its `forced_reason` where the source shows it |
| `POST /` | `{kind, variant, channel, enabled}` - sets one, with `subscribe()`, made or replacing the ones it covers: `201` either way; no key needed. No `channel` is every channel the kind leaves to the caller |
| `DELETE /{id}/` | forgets one, so the policy decides again |

A subscription to a kind whose audience can't include the caller (`in_audience` false) is refused, a `409`
with code `not_in_audience`; one already held can still be deleted.

A channel the kind leaves no choice on, a kind leaving none on any, or a forced subscription, is refused
with `409` and its code - `channel_not_chosen`, `kind_mandatory`, `subscription_forced` - in the
`{detail, code}` body, so a client tells them apart.

Each view and action's docstring is what drf-spectacular shows your API's callers, so isik's are written for
them; each documents what it takes and answers exactly - `?unread=` on the inbox, no body on the `POST`
actions, `{marked}` from `read-all/`.

## `DeviceViewSet`

The caller's own devices - where pushes go.

| route | |
|---|---|
| `GET /` | them, with `is_active` false for one whose token its service said is dead |
| `POST /` | `{platform, token, environment, app_id}` - registers it, with `register_device()`: made, or, registered before by anyone, made the caller's and active again - `201` either way; no key needed. A browser posts `{platform: "web", token: <its subscription's endpoint>, p256dh, auth}` - `400` unless they're a push subscription; `auth` is never shown back |
| `DELETE /{id}/` | forgets one - at sign-out on that phone; no `If-Match` needed |
| `POST forget/` | `{platform, token}` - forgets the caller's device with that token, with `forget_device()`; `204` whether there was one or not, and another's is left be; neither key nor `If-Match` needed |
| `GET web-push-key/` | `{vapid_public_key}` - the VAPID key's public half a browser subscribes with, or `null` without `PUSH['WEB']` |

An app posts its token whenever it starts or the token changes: registering is idempotent, so neither a key
nor a version is asked for.

## Whose endpoints, and whose deliveries

Whose endpoints a caller sees - and so whose deliveries - is yours to say, and both views refuse to
guess. One line does it when the endpoint has a field naming its owner:

```python
class MyEndpointViewSet(EndpointViewSet):
    owner_field = "user"                     # filtered on, and given to a new endpoint

class MyDeliveryViewSet(DeliveryViewSet):
    owner_field = "user"
```

`owner_field` scopes what a caller sees through the API; `ENDPOINT_OWNER_FIELD` scopes what the channel
sends each endpoint. Set them alike - `isik.E014` holds them to it - or a caller's endpoints receive other
owners' notices (see [owned endpoints](channels.md#webhook)).

`owner(request)` is the owner - `request.user` by default; override it for another
(`request.user.organization`). Or override `get_queryset()` (and `perform_create()`) outright. isik's own
`Endpoint` has no owner, deliberately - that's what swapping it is for.

Each endpoint is shown with its kinds, read from a prefetch where its queryset carries one -
`.prefetch_related(*endpoint_kinds_prefetches())`, as isik's `get_queryset()` does - so a list costs the same
queries for one endpoint as for a hundred. A `get_queryset()` of your own, or a view of your own over
`endpoint_serializer(model)`, adds it the same way; without it, each endpoint's kinds are a query of their own.

Each viewset's `model` is the configured one - the project's, when it's swapped - read with no request,
so isik's checks (`isik.E002`) and drf-spectacular find it, and the schema types each `{id}`. A
`get_queryset()` of your own that reads the request keeps that with `@none_during_schema_generation`
(from `isik.django.drf.viewsets.schema_generation`), as isik's do.

## `EndpointViewSet`

| route | |
|---|---|
| `GET`, `POST`, `GET /{id}/`, `PATCH`/`PUT`/`DELETE /{id}/` | the endpoints, each with `kinds: [{kind, variant}]` |
| `POST /{id}/rotate-secret/` | a new secret, the old one signing beside it |
| `POST /{id}/finish-rotation/` | drops the old one |
| `POST /{id}/unpark/` | sends to a parked endpoint again |
| `GET /versions/` | `{current, oldest, changes: [{version, note, kinds}]}` - the webhook versions kept |

An endpoint's version is its `updated_at`, which its kinds move too - so each write to one names it with
`If-Match`. Its secret is in the response that creates it, and `rotate-secret`'s - never anywhere else,
and neither is replayed. `kinds` naming a kind twice, a variant it doesn't declare, one kind both for
every variant and for some, or a kind whose webhook policy is `never`, is refused with a message saying so.
`webhook_version` is the webhook version the endpoint's deliveries are shaped as - the current one unless a create
names another, and moved with a `PATCH`; one retired or not yet declared is refused.

## `DeliveryViewSet`

The webhook deliveries to the caller's endpoints, newest first, each with its attempts.

| route | |
|---|---|
| `GET /`, `GET /{id}/` | them |
| `POST /{id}/retry/` | sends an abandoned one again (`retry_delivery()`) - a 400 saying why when it can't be, such as a parked endpoint |

## `KindNarrowingViewSet`

The narrowings of the partition the request is in (see [Kinds](kinds.md#a-partitions-say-narrowings)). It asks
only that the caller is signed in: who may narrow the kinds is the project's to say, in its `permission_classes`.

| route | |
|---|---|
| `GET /`, `GET /{id}/` | them, `{id, kind, channel, policy}`, by kind then channel |
| `POST /` | `{kind, channel, policy}` - sets one, with `narrow()`, made or replacing the one before: `201` either way; no key needed |
| `DELETE /{id}/` | lifts one; no `If-Match` needed |

A channel the kind leaves no choice on, or a policy above the kind's there, is refused with `409` and its code -
`channel_not_narrowed`, `narrowing_raises` - in the `{detail, code}` body.
