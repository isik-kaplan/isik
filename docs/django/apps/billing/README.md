# Billing

`isik.django.apps.billing` turns a store's subscriptions into feature grants (`isik.django.apps.features`). A
provider's webhooks arrive through the inbound app (`isik.django.apps.inbound`); a backend reads each one as a
billing event; the app settles the holder's grants of the features the event's entitlements map to, and writes the
subscription as the store last told of it. Access is a feature, never the provider: what a feature opens is checked
with `has_feature()` or `requires_feature()` whichever store sold it, and a grant made by hand or
from a trial stands beside a store's.

Install it with the `billing` extra, beside the features and inbound apps:

```python
INSTALLED_APPS = [..., "isik.django.apps.features", "isik.django.apps.inbound", "isik.django.apps.billing"]
```

## The setting

```python
ISIK["DJANGO"]["BILLING"] = {
    "BACKEND": "isik.django.apps.billing.revenuecat.RevenueCat",
    "OPTIONS": {"SECRETS": [env("REVENUECAT_WEBHOOK_SECRET")]},
    "ENTITLEMENTS": {"pro": "pro"},
    "PRODUCTS": {"acme_pro_lifetime": ["pro"]},
    "LEEWAY": timedelta(days=1),
    "PERIODS": {"acme_pro_monthly": "monthly", "acme_pro_yearly": "yearly"},
    "SUBSCRIPTION_MODEL": "billing.Subscription",
}
```

- `BACKEND` - the `BillingBackend` reading the provider's webhooks, by its dotted path. Its `name` is the inbound
  source's - received at `<name>/` under `inbound_urls()` - and the source of the grants it settles, which must be
  one of the features app's `GRANT_SOURCES`.
- `OPTIONS` - the backend's own, a dict.
- `ENTITLEMENTS` - `{the store's entitlement: the declared feature it grants}`. An entitlement it doesn't name grants
  nothing.
- `PRODUCTS` - `{product: [the declared features it grants]}`, for an event that names no entitlements: it grants
  its product's features. Unset, such an event grants nothing.
- `LEEWAY` - a timedelta: how long past the store's expiry a grant lasts, so a renewal told late doesn't cut a payer
  off. `timedelta(0)` ends the grant with the store's period.
- `PERIODS` - `{product: its period}`, the subscription's `period` for display, as the backend's `period(event)` reads
  it. A product it doesn't name has none.
- `SUBSCRIPTION_MODEL` - the project's subscription model.

`BACKEND`, `ENTITLEMENTS`, `LEEWAY` and `SUBSCRIPTION_MODEL` are required. `isik.E035` (`Check.BILLING`) refuses a
key it doesn't know, one required and missing, a backend that can't be imported or isn't a `BillingBackend`, one
granting from a source not in `GRANT_SOURCES`, `ENTITLEMENTS` naming a feature not declared, `PRODUCTS` that isn't a
dict of lists of declared features, a `LEEWAY` that isn't
a timedelta of zero or more, a subscription model that isn't an `AbstractSubscription`, and the inbound app not
installed.

## The subscription model

The project declares it, on `AbstractSubscription`:

```python
from isik.django.apps.billing.bases import AbstractSubscription


class Subscription(AbstractSubscription):
    pass
```

One row per store subscription: `holder` (the features app's holder), `reference` (the store's id for it, unique -
its grants' reference), `product`, `store` (the store that sold it, as the provider names it - an event naming none
keeps it), `period`, `renews`, `in_trial`, `billing_issue`, `expires_at` (the store's, without
the leeway; null for a purchase for life) and `last_event_at`. It's what an account screen shows. It never decides
access: the grants do.

`has_renewing_subscription(holder)` (`isik.django.apps.billing.operations`) says whether the holder has one that
renews and hasn't ended - one the store keeps charging, which a delete-account screen warns of.

## Applying an event

`apply(event, source=..., received_at=None)` applies one `BillingEvent` - the inbound handler the app declares calls
it with each event the backend reads, inside the transaction marking the inbound event handled, and the time the
inbound event was received. An event whose `at` is None happened at `received_at`; with neither, `apply()` raises
`ValueError`. It returns the subscription as it now stands, or None where the event changed nothing; a transfer
returns the subscriptions it moved.

| kind            | grants                                        | `renews` | `billing_issue` |
|-----------------|-----------------------------------------------|----------|-----------------|
| `started`       | settled until `expires_at` + `LEEWAY`         | true     | false           |
| `renewed`       | settled until `expires_at` + `LEEWAY`         | true     | false           |
| `uncancelled`   | settled until `expires_at` + `LEEWAY`         | true     | false           |
| `cancelled`     | settled until `expires_at` + `LEEWAY`         | false    | false           |
| `billing_issue` | settled until `expires_at` + `LEEWAY`         | true     | true            |
| `expired`       | revoked                                       | false    | false           |
| `refunded`      | revoked                                       | false    | false           |
| `transferred`   | moved to the receiving holder                 | -        | -               |

Grants are settled with `settle()` (see [../features/](../features/README.md)), from the backend's `name`, under the
subscription's reference: one grant stands per feature and subscription, and a renewal revokes the period ended and
writes the next. A feature `ENTITLEMENTS` maps that the event's entitlements no longer include - a product change
to a smaller plan - is revoked; so is one only `PRODUCTS` names. A granting event (`started` to `billing_issue`)
arriving once its `expires_at` + `LEEWAY` has passed is applied as `expired`. Nothing is deleted: a revoke is the grant's `status`, and its history says when.

Events arrive late and out of order. One older than the last applied to its subscription changes nothing. The
first event of a subscription names its holder - the first of the event's ids that is a holder's key; an id that
isn't (a provider's anonymous one) names nobody, and an event naming nobody changes nothing. An event naming no
reference is about the holder's subscription to its product - a new one's reference is `"<holder's key>:<product>"` -
or, naming no product either, the holder's only subscription; where the holder has several, it changes nothing. An event naming no product is about its subscription's: its period and `PRODUCTS` features are that product's,
and the product stays as stored. From then on only a
transfer moves it: a transfer moves the subscriptions of the holders it's from - the one it names, where it names
one - and their grants to the first holder it's to; to nobody of ours, their grants are revoked and the rows deleted.

## RevenueCat

`isik.django.apps.billing.revenuecat.RevenueCat`, named `revenuecat`. The app configures RevenueCat's SDK with the
holder's key as the app user id, so an event's `app_user_id`, `original_app_user_id` and `aliases` name the holder.
`OPTIONS["SECRETS"]` are the Authorization header values set in RevenueCat's dashboard - more than one while one is
rotated out - checked against the header in constant time; a request matching none is answered 401. Each event is
written down once by its id, so a resend is applied once.

| RevenueCat's type                                   | kind            |
|-----------------------------------------------------|-----------------|
| `INITIAL_PURCHASE`                                  | `started`       |
| `RENEWAL`, `PRODUCT_CHANGE`, `SUBSCRIPTION_EXTENDED` | `renewed`       |
| `CANCELLATION`                                      | `cancelled`     |
| `CANCELLATION` with `cancel_reason` `CUSTOMER_SUPPORT` | `refunded`    |
| `UNCANCELLATION`                                    | `uncancelled`   |
| `BILLING_ISSUE`                                     | `billing_issue` |
| `EXPIRATION`                                        | `expired`       |
| `TRANSFER`                                          | `transferred`   |

Every other type - `TEST`, `NON_RENEWING_PURCHASE`, and the rest - is handled and changes nothing. The reference is
`original_transaction_id`, the entitlements `entitlement_ids`, the expiry `expiration_at_ms`, the event's time
`event_timestamp_ms` (None without one), the store `store`, and `in_trial` is `period_type` `TRIAL`. A trial's length says nothing of the plan's period,
which is why `period` is read from `PERIODS`.

## A backend of its own

A `BillingBackend` (`isik.django.apps.billing.backends`) has a `name` and four methods: `verifier()`, the inbound
verifier its requests are checked by (`SharedSecret`, `IsikSignature`, or its own); `event_id(request, payload)` and
`event_type(request, payload)`, as `declare_source()` takes them; and `event(payload)`, the `BillingEvent` a payload
is - its `kind` (`EventKind`), `at`, `reference`, `holder_ids` (the likeliest first), `product`, `entitlements`,
`expires_at`, `in_trial`, `store`, and a transfer's `transferred_from` and `transferred_to` - or None for one the app has
nothing to do with. `period(event)` is the period the subscription is shown with; it reads `PERIODS` by the event's
product, and a backend reading it off the provider's products overrides it.
