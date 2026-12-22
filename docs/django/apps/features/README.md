# Features

`isik.django.apps.features` (label `isik_features`) - features granted to a holder, and settings a holder
chooses within what their features allow, which staff can force. The holder is whatever a project says:
the user, in a project where each person has their own plan, or an organization.

```python
INSTALLED_APPS = [..., "isik.django.apps.features"]

ISIK = {
    "DJANGO": {
        "FEATURES": {
            "SETTINGS": "accounts.feature_settings",              # the module declaring them
            "GRANT_SOURCES": ("manual", "trial", "subscription"),
            "HOLDER_MODEL": "accounts.Organization",               # default: AUTH_USER_MODEL
            "OVERRIDES_MODEL": "accounts.OrganizationOverrides",
        },
    },
}
```

Then `migrate`. Every declared feature is mirrored into its catalog row after each `migrate`, like a
notification kind. A catalog row is keyed by its `id`, with its `name` unique, and a grant stores that `id`.
Everything here takes and answers with names, and finds the row by a join.

## Features

A feature is declared in code, once, and its name handed around as the object:

```python
# accounts/feature_settings.py
from isik.django.apps.features.declarations import declare_feature

WEBHOOKS = declare_feature("webhooks", label=_("Webhooks"), description=_("Send events to your own URLs."))
BETA = declare_feature("beta", label=_("Beta"))
INTERNAL = declare_feature("internal_flag", label=_("Internal"), visible_to_holder=False)
```

A **grant** brings one to a holder, from one of `GRANT_SOURCES`, between two times:

```python
from isik.django.apps.features.operations import grant, revoke
from isik.django.apps.features.resolution import has_feature

grant(org, WEBHOOKS, source="subscription", reference=invoice.number)
grant(org, BETA, source="trial", expires_at=now + timedelta(days=14))
revoke(org, BETA)                         # every grant of it not revoked yet; returns how many
revoke(org, WEBHOOKS, source="subscription", reference=invoice.number)  # only that source's, under that reference
has_feature(org, WEBHOOKS)                # in force now: started, not expired, not revoked
```

`source=` and `reference=` narrow a revoke to the grants from one source, and under one reference: a refund
ends the grant of the purchase refunded, and a grant made by hand, or from another source, stands.

`settle()` keeps one grant per source and reference, whose end moves - a subscription's, renewed each period:

```python
from isik.django.apps.features.operations import settle

settle(org, WEBHOOKS, source="subscription", reference=subscription.id, expires_at=period_end)
```

A grant standing under that source and reference with that end already is kept as it is. Otherwise what stands is
revoked and a grant starting now written in its place, in one transaction, and only what that moved is told: a
renewal tells nothing, one coming after the old end had passed tells the feature held again. Each period is a row,
every one under the same reference. The billing app ([../billing/](../billing/README.md)) settles a store's
subscriptions this way.

`grant()` and `settle()` hand the grant model plain values - the feature's key and the database's clock, read in one
query - so a project's grant model running `full_clean()` as it's saved validates every grant isik writes.

Grants are a ledger. A database trigger refuses a delete, a TRUNCATE and every update except a revoke -
`status` from `active` to `revoked`, once, never undone - and a grant written already revoked; a grant after
a revoke is a new row. When it was revoked is its history's to say: the grant model is tracked
(`@track_events()`, isik's own already is), and that history is the only record of the moment. A read about
now tests `status`, a column; the boundary sweep, asking what a holder had at a moment past, reads the revoke
from history (`revoked_after()`), and `features_at(holder, when)` does for any moment but now. `isik.E017`
refuses a grant model with no history, one whose history can be edited or leaves `status` out, and one whose
update events don't record a change of it. `has_feature()` and `effective()` cache what a holder holds on the holder object, so a list view
pays one lookup; `forget(holder)` drops it, as every write here does. Each half is asked for only when a
read needs it - a setting with no feature never asks for the grants - and not at all when the caller
loaded it with the holder:

```python
from django.db.models import Prefetch
from isik.django.apps.features.swapping import get_grant_model

Organization.objects.select_related("setting_overrides").prefetch_related(
    Prefetch("feature_grants", queryset=get_grant_model().objects.select_related("feature"))
)
```

That needs a `related_name` on the holder key - redeclare it on your own model; isik's is `"+"`. Load each
grant's feature with it: a grant keys its feature by id, and the names are what a check asks about - grants
loaded without their features are read again, one query per holder, as if none were loaded. Only the
grants in force are counted, and `forget()` drops what was loaded too, so a write is never answered from
rows read before it. An unsaved holder holds nothing and asks nothing.

### Checking one

```python
from isik.django.apps.features.drf import HasFeature
from isik.django.apps.features.guards import requires_feature

class EndpointViewSet(...):
    permission_classes = [IsAuthenticated, HasFeature("webhooks")]   # a 403 without it

guard = requires_feature("webhooks")
guard(org)                                # raises FeatureMissing (code "feature_missing") without it
```

A feature never implies a permission - check both. `isik.E017` refuses a feature that unlocks no setting
and that neither `HasFeature` nor `requires_feature()` checks: a feature nothing reads.

`has_feature_expression(feature)` is `has_feature()` as a database expression, for filtering holders:
`Organization.objects.filter(has_feature_expression("webhooks"))`.

### Holding every feature

A grant records what a holder was given - a subscription, a trial. A holder that's given nothing and still
holds every feature - the platform's own organization, a customer of nobody - is named by `HOLDS_EVERY_FEATURE`:

```python
"FEATURES": {
    "HOLDS_EVERY_FEATURE": Q(schema_name="public"),   # a Q over the holder model
    # or "is_platform" - a boolean field of it, a GeneratedField among them
}
```

A holder it names holds every declared feature, with no grant row: `has_feature()`, `held_features()`,
`features_at()`, `effective()` - every setting resolves as unlocked - and in SQL, `effective_expression()` and
`has_feature_expression()`. A grant to it, or a revoke, moves nothing, and tells nothing.

- A field is read off the holder - no query, and a list of holders asks nothing more.
- A `Q` of exact lookups on the holder's own columns - `Q(schema_name="public")`, `name__exact`, `~`, `|`, `&`
  and `^` of them, a key by its column (`owner_id=...`) - is read off the holder as loaded: no query, an unsaved
  holder too. A column the holder was loaded without (`only()`/`defer()`), a column with a `db_collation` of its
  own, or a value that's an expression is asked of the row instead.
- Any other `Q` - a relation, another lookup - is asked of the holder's row once, and kept with its cache: one
  query per holder, and none for an unsaved one, which holds none.

`isik.E017` refuses anything else: a field that isn't boolean, a name that isn't a field.

### When a grant starts or ends

A grant crossing its `starts_at` or `expires_at` changes what a holder has with no row written, so
nothing would say so. `sweep_boundaries()` does: it tells each boundary crossed since its last run
(`feature_changed`, and `setting_changed` for each setting that moved), each as of its own moment and in
their order - a trial starting and ending between two sweeps is told as both. What a grant changes as it's
written - one starting now, or already started - `grant()` tells then, so the sweep tells each boundary
once. Its first run only notes where it starts.

Run it from beat - it's the scheduled task `isik.features.sweep`, every minute ([scheduling](../scheduling/README.md)).
In `celery.py`, before Django is set up:

```python
from isik.django.scheduling import merge_beat_schedule

merge_beat_schedule(app)
```

or from a cron, with `manage.py features --sweep`.

That's `ISIK["DJANGO"]["FEATURES"]["SWEEP"] = "interval"`, the default: a run every so often, whether a boundary is near
or not. `"next_boundary"` runs it when one is due instead:

```python
ISIK = {"DJANGO": {"FEATURES": {"SWEEP": "next_boundary"}}}                      # SWEEP_LOOKAHEAD: an hour unless set

override_scheduled_task("isik.features.sweep", every=timedelta(hours=1))        # now only the backstop
```

- Each `grant()` with a start or an end still to come, once it's committed, and each sweep, schedule one
  run (`schedule_next_sweep()`) at the next boundary - through Celery's `eta`, so it needs Celery.
- None is further off than `SWEEP_LOOKAHEAD`: a boundary weeks away is reached by runs an hour apart, so
  no broker holds a message for weeks - Redis's `visibility_timeout` would otherwise deliver it twice.
- The cursor's `next_sweep_at` keeps one pending: a grant whose boundary is later than it schedules
  nothing. A revoke schedules nothing either - the run at its old boundary finds nothing to tell.
- A run the broker lost is caught by the beat, kept as a backstop at whatever interval you choose; its
  `next_sweep_at` being past, the next grant or sweep schedules again.
- With no grant to start or end, nothing is scheduled at all - only the backstop runs.

Every run reads the boundaries since the last, so one early, late, twice or lost changes when a boundary
is told, never whether.

## Settings

A setting is a value a holder chooses, typed by a model field, with a default until they do:

```python
from isik.django.apps.features.declarations import AtMost, OnHolder, declare_setting

declare_setting(
    "max_endpoints", models.PositiveIntegerField(validators=[MaxValueValidator(50)]), 0,
    feature=WEBHOOKS,                    # without it: the default, 0, and the holder can't change it
    label=_("Webhook endpoints"),
)
declare_setting(
    "token_lifetime_days", models.PositiveIntegerField(), 30,
    feature=LONG_LIVED_TOKENS, without_feature=AtMost(90),   # without it: their own, at most 90
    label=_("Token lifetime"),
)
declare_setting(
    "two_factor_required", models.BooleanField(), False,
    label=_("Require two-factor"),
    request_policies=(RecentlyReauthenticated,),             # its change passes these too
)
declare_setting("display_name", models.CharField(max_length=100), "", own=OnHolder("name"), label=_("Name"))
```

- **`without_feature`** - what a setting needing a feature is while the holder lacks it: `Default()` (the
  default, and they can't change it), `Fixed(value)` (that value, and they can't change it - 0 endpoints
  without webhooks, 5 with them), or `AtMost(n)`/`AtLeast(n)`, their own value clamped to a bound.
- **`holder_may_change=False`** - the holder reads it and can't change it over the API; staff set it with
  `set_setting()` or `force_setting()`. `MAY_CHANGE_SETTING` stays the answer for the rest.
- **`own`** - where the holder's own value lives: `OnOverrides()` (a column on the overrides row, the
  default), or `OnHolder("field")`, a field of the holder itself - for a setting already part of the
  holder's own model and API.
- **`OnHolder("field", resolved_as="name")`** - the holder reads the setting at `name` as it's in force,
  and setting `name` sets its own value in `field`:

  ```python
  class Organization(models.Model):
      mfa_policy_own = models.CharField(max_length=20, db_column="mfa_policy")   # its own choice

  declare_setting("mfa_policy", ..., own=OnHolder("mfa_policy_own", resolved_as="mfa_policy"))

  organization.mfa_policy            # what's in force - forced, locked, or its own
  organization.mfa_policy = "totp"   # its own choice, saved with organization.save()
  ```

  `name` is never `field`, nor any other field of the holder: Django's `save()` and `refresh_from_db()`
  read a field through its attribute, and would keep a forced value as the holder's own - which a release
  could then never undo. `db_column` keeps the column where it was. Anything that reads `name` and writes it
  back - a form, a serializer - writes what was in force as the holder's own: write a setting through its
  own field, or `set_setting()`.
- **`visible_to_holder=False`** - kept out of the holder's listing; staff's alone.
- **`null_label`** - what a person reads for None, for a setting where None means something: a cap with no
  limit, a color that's the site's own. Giving it is what lets the setting be None - every other setting always
  has a value, and `isik.E017` refuses a field with `null=True` or a default of None without it. **A setting
  with a `null_label` has None as its default** (`isik.E017` refuses another): a holder's own value of None and
  no choice at all are the same column, so None has to be what no choice means.

  ```python
  declare_setting(
      "max_webhook_endpoints", models.PositiveIntegerField(null=True), None,
      own=OnOverrides(), holder_may_change=False,
      label=_("Webhook endpoints"), null_label=_("No limit"),
  )
  force_setting(org, "max_webhook_endpoints", 3, source="staff", reason=...)     # capped at 3
  force_setting(org, "max_webhook_endpoints", None, source="staff", reason=...)  # forced to no limit
  ```

  It's listed as `<kind>_or_null` - `int_or_null` here - so a generated client types None into these settings
  alone: `null_label` beside the value, or, for a choice, None among `choices` with the label. A field
  already listing `(None, ...)` in its choices is refused beside a `null_label`, so the label has one source.
  Under `AtMost(n)` or `AtLeast(n)`, a holder without the feature whose value is None gets `n` - no limit,
  clamped to a limit. That's what Postgres' `LEAST` and `GREATEST` answer for a NULL, so `effective()` answers
  it too: the Python and the SQL (`effective_expression()`) must never differ.

  A project's own endpoint setting or forcing a value passes None through to the setting - `set_setting()` and
  `force_setting()` take it where the setting has a `null_label` and refuse it where it hasn't. A field of its
  own that refuses null first lets the Python API set "no limit" and the HTTP API not.

Labels and descriptions are lazy-translated text shown to holders - after declaring them, run
`makemessages` and clear the fuzzy guesses it writes (see [kinds](../notifications/kinds.md#what-a-person-reads-labels-and-messages)).

The types the API knows are bool, int, decimal, float, duration, text, and choice - any field with
`choices` - each also as `<type>_or_null` for a setting with a `null_label`.

### The overrides model is the project's

isik ships no overrides model: its columns are the project's settings. Declare it in your own app, track
its history, and point the setting at it:

```python
from isik.django.apps.common.db.history import track_events
from isik.django.apps.features.bases import AbstractOverrides

@track_events()
class OrganizationOverrides(AbstractOverrides):
    """An organization's settings."""
```

`OnOverrides()` is the default: a setting declared without `own=` keeps the holder's own value on this row,
not on the holder - the holder model has no field for it. Read it with `effective()` or
`effective_expression()`, write it with `set_setting()`:

```python
declare_setting("max_members", models.PositiveIntegerField(), 10, label=_("Members"))   # OnOverrides()

effective(org, "max_members").value                                      # what's in force
Organization.objects.filter(pk=org.pk).annotate(cap=effective_expression("max_members"))
set_setting(org, "max_members", 25)                                        # the row's max_members column
OrganizationOverrides.objects.get(holder=org).max_members                  # its own choice, None until made
```

`ISIK["DJANGO"]["FEATURES"]["SETTINGS"]` is imported before the class is built, and each declared setting adds its
columns: `<name>` (where it's `OnOverrides`), and `<name>_forced`, `<name>_forced_value`,
`<name>_forced_source` and `<name>_forced_reason`, with a constraint that they're all set or none are.
Adding a setting is a `makemigrations` in your app. A row is made on the holder's first write; until then
every setting is its default. A constraint or index of your own over these columns names itself within
Postgres' 63 characters - `fitted_name(table, suffix)` (`isik.django.apps.common.db.constraints`), as isik's
own do, since a long setting name makes a long column name.

`isik.E017` refuses an overrides model that isn't tracked - who forced a setting, when and why is its
history - a grant model whose history can't say when each grant was revoked, and a holder key that cascades.
A grant model of your own is tracked like the overrides one: `@track_events()` on it.

### What a setting is: `effective()`

```python
from isik.django.apps.features.resolution import effective, effective_expression

effective(org, "token_lifetime_days")
# Effective(value=90, origin="limited", source=None, reason=None)
```

In this order: **forced** (staff's value) → **feature_missing** (the default, for want of the feature) →
**limited** (their own, clamped for want of it) → **own** (their choice) → **default**.
`effective_expression(name)` is the same answer as a database expression, to filter or annotate holders
by: `Organization.objects.alias(lifetime=effective_expression("token_lifetime_days")).filter(lifetime__gt=30)`.

### Changing one

```python
from isik.django.apps.features.operations import (
    force_setting,
    release_everything_forced_by,
    release_setting,
    set_setting,
)

set_setting(org, "token_lifetime_days", 60)           # the holder's own value
force_setting(org, "token_lifetime_days", 30, source=STAFF, reason="...")   # theirs is kept
release_setting(org, "token_lifetime_days")           # their 60 is back
release_everything_forced_by(org, source=ARCHIVED, by_operator=False)   # every force ARCHIVED made: a count
```

`release_everything_forced_by()` lifts every force one source made on a holder, and nothing another made -
so an automation forcing several settings (archiving an organization, say) undoes itself from the row as it
is, never from a list of its forces kept beside it that drifts the first time a setting joins it.

`set_setting()` refuses a forced setting (`SettingForced`, code `setting_forced`), one locked for want of
its feature (`SettingLocked`, `setting_locked`), and a value its field doesn't take (`SettingInvalid`,
`setting_invalid`) - each a `SettingRefused`.

### Force sources

Who or what forces a value is a **force source**, declared once - and what it allows lives on the source,
not on each row. Notifications' forceable subscriptions take the same sources.

```python
from isik.django.apps.common.forcing import declare_force_source

STAFF = declare_force_source("staff", label=_("Staff"), shows_reason_to_holder=True)
REVIEW = declare_force_source("account_review", label=_("Account review"), operator_may_release=False)
AUTOMATED = declare_force_source("automated", reason_floor=5)
```

- `reason_floor` - how long a reason has to be (40 by default: one worth reading).
- `operator_may_release` - False: only the source lifts it - `release_setting(..., by_operator=False)`.
- `shows_reason_to_holder` - whether the holder may read the reason; an internal one stays with staff.

A declared source is its name, as a declared feature is: a force's row stores the name, so
`overrides.theme_forced_source == STAFF` holds. Two sources compare by name alone, so make one only with
`declare_force_source()`, which refuses a name declared twice - never `ForceSource(...)` by hand.

## Effects

An **effect** is a set of values that follow from the features a holder holds - a storage quota, days of history,
how many collaborators - kept as rows staff edit, so tuning what a plan gives needs no release. Each topic is a model
of the project's own, a subclass of `AbstractFeatureEffect`, with a column per value made by `effect_field()`:

```python
from django.contrib.postgres.fields import ArrayField
from isik.django.apps.features.effects import AbstractFeatureEffect, Combine, effect_field


class Storage(AbstractFeatureEffect):
    quota_gb = effect_field(models.PositiveIntegerField(verbose_name=_("quota (GB)")), baseline=5, combine=Combine.MAX)
    version_days = effect_field(models.PositiveIntegerField(verbose_name=_("history")), baseline=7, combine=Combine.MAX)
    public_links = effect_field(models.BooleanField(verbose_name=_("public links")), baseline=False, combine=Combine.ANY)
    formats = effect_field(
        ArrayField(models.CharField(max_length=10), verbose_name=_("formats")), baseline=["pdf"], combine=Combine.UNION
    )
```

An `ArrayField` column needs `django.contrib.postgres` in `INSTALLED_APPS`.

A row is one feature's: what holding it changes, each column null where it changes nothing - one row a feature. The
row with no feature, if staff add one, changes the baseline: the value of a column nobody's features set, else the
`baseline` its declaration gives. Free is holding nothing, never a feature. A migration makes no rows.

A holder's value of each column, `Storage.for_holder(org)`:

1. the holder's **plans** - the features it holds that aren't add-ons - combine by the column's `combine`: the
   largest (`MAX`), the smallest (`MIN`), any true (`ANY`), every item (`UNION`);
2. the baseline fills a column no plan sets - so a plan may lower a value as well as raise it;
3. each **add-on** it holds then adds its own value on top: a number is added, a list's items joined, a boolean
   or-ed. An add-on is a feature declared `declare_feature(..., adds=True)`. Its number is always a delta, a `MIN`
   column's too.

So with Pro at 100 GB, Team at 200 GB and Extra Storage at +50 GB: Pro and Team give 200, Pro and Extra Storage 150,
Extra Storage alone 55. The features are those in force for the holder, as a set: two grants of one feature in force
together - a trial running into a subscription - count once. A holder `HOLDS_EVERY_FEATURE` names gets every plan and
no add-on.

**Changing a row changes the value for everybody holding its feature, at once**: no grant moves, and `settle()` has
nothing to do - that is what tuning a plan is. For a value staff set for one holder, use a setting:
`declare_setting(..., own=OnOverrides(), holder_may_change=False)`. An effect is for a value that follows from what a
holder holds.

| read | answers |
|---|---|
| `Storage.for_holder(holder)` | `{column: value}` - every column, for the holder |
| `Storage.for_feature(feature)` | `{column: value}` - the columns its row sets; `None` for the baseline row's |
| `row.sets()` | the same, for a row in hand - an editor's "inherits the baseline" is a column it leaves out |
| `summary(feature, complete=False)` | `{"effects": {key: {label, fields, changed, values}}, "settings", "unlocks"}` |
| `summary_for(holder)` | `{key: {label, fields, values}}` - every effect's values for the holder |
| `unlocks_anything(feature)` | whether holding it changes anything |

An effect's key is its model's `"<app_label>.<model_name>"`. In a summary, `changed` names the columns the feature's
row sets, and `values` is, for a plan, every column as holding it alone gives it, and for an add-on, what it adds. An
effect it has no row in is left out unless `complete`. `settings` names the settings it unlocks, and `unlocks` labels
what it unlocks in code alone - `declare_feature(..., unlocks=[_("Priority support")])`.

`unlocks_anything()` is true for a feature that unlocks a setting, is checked in code, declares `unlocks`, or has a row
in an effect - what a grant's `clean()` asks when it refuses a grant that would change nothing. The startup check that
a declared feature does something (`isik.E017`) counts an add-on, `unlocks`, and - once the project has an effect -
every feature, as rows are data it can't read.

## Signals

- `setting_changed(holder, name, before, after)` - a setting's resolved value moved, whatever moved it: a
  force, a release, the holder's own write, a feature granted, revoked, started or ended. `before` and
  `after` are `Effective`s.
- `feature_changed(holder, feature, held)` - a feature came into force for a holder, or went out of it.

isik sends them and stops. Reaching the holder's people - signing them out when `two_factor_required` is
forced on, say - is a receiver of yours.

## Erasing a holder

Grants and overrides refuse a delete, and their history outlives them, so a cascading holder key would be
refused by the database and leave the history behind - `isik.E017` refuses one. The holder key's
`on_delete` is `ERASE` instead (`isik.django.apps.features.bases.ERASE`): deleting the holder erases its
grants, its overrides and their history in the delete's own transaction, so a delete that fails erases
nothing.

`erase_holder(holder)` does the same without the delete - for an erasure request that keeps the holder.

A project that would rather refuse the delete - so a holder with grants is never deleted by accident -
redeclares the key on its own model with `on_delete=models.PROTECT`, and calls `erase_holder()` before a
delete it means. Only the keys declared `ERASE` are erased.

## Configuration

`ISIK["DJANGO"]["FEATURES"]`, every key optional. A hook is a callable or its dotted path.

| key | default | |
|---|---|---|
| `SETTINGS` | `None` | the module declaring the settings |
| `HOLDER` | `None` | `f(request)` - the holder a request is about; `request.user` by default |
| `IN_HOLDER_SCHEMA` | `None` | a context manager entered around every read and write of grants and overrides - where they live |
| `HOLDS_EVERY_FEATURE` | `None` | the holders holding every feature with no grant - a `Q` over the holder model, or a boolean field's name |
| `GRANT_SOURCES` | `("manual",)` | the sources a grant may name |
| `SHOW_GRANT_SOURCE` | `False` | whether `GET features/` shows a grant's source and reference |
| `FEATURES_VISIBLE`, `SETTINGS_VISIBLE` | `None` | `f(request, holder)` - the names the views show; every one declared visible by default |
| `MAY_CHANGE_SETTING` | `None` | `f(request, holder, name)` - may this request change it; by default, when the holder is the requester |
| `PEOPLE` | `None` | `f(holder)` - who a notice about the holder reaches (`HolderPeople`); the holder, when it's a user |
| `SWEEP` | `"interval"` | how the boundary sweep runs: `"interval"` from a beat, or `"next_boundary"`, each run scheduled at the next boundary (needs Celery) |
| `SWEEP_LOOKAHEAD` | an hour | with `"next_boundary"`, the furthest ahead a run is scheduled |

## Owning the models

Each model is swappable - `"FEATURE_MODEL"`, `"GRANT_MODEL"` and `"SWEEP_MODEL"` in `ISIK["DJANGO"]["FEATURES"]` - on
`AbstractFeature`, `AbstractFeatureGrant` and `AbstractSweepCursor`, with `get_feature_model()` and so on.
The overrides model is always yours. isik's own tables are `isik_feature`, `isik_feature_grant` and
`isik_sweep_cursor`.

**A holder that isn't the user needs a grant model of yours.** isik's own `FeatureGrant` is keyed to
`AUTH_USER_MODEL` - its migration can only name a holder fixed when it was written - and `isik.E017`
refuses it beside another holder:

```python
class OrganizationFeatureGrant(AbstractFeatureGrant):     # its holder key: the HOLDER_MODEL
    """An organization's grants."""

# settings.py: ISIK["DJANGO"]["FEATURES"]
"GRANT_MODEL": "accounts.OrganizationFeatureGrant",
```

The migration creating the models you own runs before isik's, which points at them - Django resolves a
swapped model's app to its first migration, and yours may come later:

```python
class Migration(migrations.Migration):
    run_before = [("isik_features", "0001_initial")]
```

## Telling the holder

With notifications installed, declare kinds on the grant or overrides model with `@notifies` and the
`HolderPeople()` audience - the people `PEOPLE` names for the holder the notice's snapshot carries.

See [the REST views](rest.md) for what a client sees.
