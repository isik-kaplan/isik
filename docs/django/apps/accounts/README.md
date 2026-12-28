# accounts

A person deleting their own account. Asking locks it at once - every session of theirs ends - and a sweep deletes it
after `DELETION_AFTER`, unless they sign back in first, which cancels it. Deleting it erases or anonymizes it, by the
backend the project picks: the person's own row, isik's tables' rows of theirs, and every model the project
registers - their history with them.

What the API asking for it looks like - and the re-authentication in front of it - is the project's.

## Setup

```python
INSTALLED_APPS = [..., "isik.django.apps.accounts"]

class User(DeletableAccount, AbstractUser):      # isik.django.apps.accounts.bases
    ...

ISIK = {"DJANGO": {"ACCOUNTS": {
    "DELETION_AFTER": timedelta(days=14),        # how long a person has to change their mind
    "DELETION_BACKEND": "isik.django.apps.accounts.backends.Anonymize",   # or Erase, the default
    "ERASURES": "users.erasures",                # the module registering the project's models
}}}

# celery.py - the sweep is the scheduled task isik.accounts.sweep_deletions, with no schedule of isik's
override_scheduled_task("isik.accounts.sweep_deletions", every=timedelta(hours=1))   # isik.django.scheduling
merge_beat_schedule(app)
```

`DeletableAccount` adds two columns to the user model, `deletes_at` and `session_epoch`. `DELETION_AFTER` has no
default - how long a person has is the project's to say - and `isik.E029` asks for it; `timedelta(0)` deletes at
the next sweep. It may also be a callable taking nothing and answering a timedelta, or its dotted path, asked at each
`request_deletion()` - for a period kept where staff can change it, a site setting's row, say:

```python
def deletion_grace():
    return SiteSettings.objects.get().deletion_grace       # a DurationField

ISIK = {"DJANGO": {"ACCOUNTS": {"DELETION_AFTER": "users.settings.deletion_grace", ...}}}
```

`isik.E029` checks the path imports, and never calls it: it may read a row that isn't there yet. An answer that
isn't a timedelta of none or more is refused with `ImproperlyConfigured`, and nothing is asked for.

## Asking, cancelling, deleting

```python
from isik.django.apps.accounts.deletion import cancel_pending_deletion, request_deletion

deletes_at = request_deletion(request.user)   # every session ended; deleted at deletes_at - asked again, the same
cancel_pending_deletion(user)                 # True when signing in cancelled a pending deletion
user.is_pending_deletion
```

- **Every session ends** when a person asks: `DeletableAccount` signs sessions with `session_epoch` beside the
  password, and asking moves it. The password stays, so the person can still sign in - and signing in is how they
  change their mind. Until the first move, a session is signed as Django signs it, so adding the mixin signs nobody
  out. API tokens are the project's: revoke them from `account_deletion_requested`.
- **Cancelling** is the login's to call - every way a person signs in (a password, a social login, an emailed code)
  calls `cancel_pending_deletion(user)` once they have, and tells them when it answers True. The login has to admit
  a pending account to do so: `is_pending_deletion` is what it reads.
- **Deleting** - `tasks.sweep_deletions` (or `deletion.sweep_deletions()`) deletes every account whose `deletes_at`
  has come; `deletion.delete_account(user)` deletes one now. Each in a transaction of its own.

Signals (`isik.django.apps.accounts.signals`): `account_deletion_requested(user, deletes_at, first)`,
`account_deletion_cancelled(user)`, and `account_deleted(user_id)` once the deleting transaction commits.
`account_deletion_requested` is sent on every request - each ends the person's sessions - with `first` True only for
the one that set `deletes_at`: a mail saying "your account will be deleted" is sent when `first` is, once.

## Erase or anonymize

| backend | the person's row | a registered model's rows of theirs |
|---|---|---|
| `Erase` | deleted, with everything its delete cascades to | deleted |
| `Anonymize` | kept as a tombstone: its registered fields set, the password unusable, inactive | `delete=True`: deleted; else kept, with `anonymize`'s fields set |

Either way, a row deleted takes its history with it, and a field anonymized is anonymized in its history's copies
too - a history row still holding the old email would undo it. A row's history is every event model tracking its
table: its model's own, and a proxy's of it (`@track_history()` over another app's model).

The history naming the person of a row no longer theirs - deleted before, or someone else's now - goes too. It's found
by the event table's copy of the key a deletion follows to them: a registered model's key or `via` (a `rows=`
registration names none), and in `Erase` each CASCADE key to the user model. A history leaving that column out keeps
those events.

Who did what, and when, stays: an anonymized person's rows still name the tombstone, and an erased person's id in a
history row's context resolves to nothing.

A backend of the project's own is a class with `delete(user)`, called inside the deleting transaction.

## What a person's rows are: `erasure()`

```python
from isik.django.apps.accounts.erasures import erasure

erasure(User, anonymize={"email": lambda user: f"deleted-{user.pk}@invalid", "first_name": "", "phone": ""})
erasure(EmailAddress, delete=True)           # allauth's - the tombstone needs none of them
erasure(SocialAccount, delete=True)
erasure(Invoice, via="account__owner", anonymize={"billing_name": ""})
erasure(Message, rows=lambda user: Message.objects.filter(sent_to=user.email), delete=True)
```

- A model is a class or `"app_label.Model"` - any model, a library's included.
- Its rows of the person are found by its one key to the user model, by the lookup `via` names, or by `rows(user)` -
  a queryset of them, for rows that name the person without a key. `via` or `rows`, not both.
- `delete=True` deletes them in either mode; `anonymize` - each field a value, or f(row) - sets them when the account
  is anonymized. Erased, every registered model's rows of the person are deleted.
- The user model itself is registered with what anonymizing sets on it - `isik.E029` asks for it with `Anonymize`.

isik registers its own tables itself, for each app installed, each deleted in either mode: subscriptions, inbox items
and devices; idempotency claims; the person's exports, with their zips; and the person's notification deliveries -
those whose email, inbox or push row names them by id, and emails to their address that name nobody - whole, with
their attempts and the errors that may quote the address. An email to their address naming someone else stays: the
address was that person's then. Features' grants and overrides go with the holder (`ERASE`).

A row deleted goes even where a protection refuses deletes - an append-only log's, as delivery attempts are.

## What the check holds you to

`isik.E029` refuses a user model that isn't a `DeletableAccount`, a `DELETION_AFTER` that isn't a timedelta, a
backend that can't be made or has no `delete(user)`, a registration that can't find its rows - and **every key to the
user model** that isn't `CASCADE`, `SET_NULL`, an `on_delete` removing the rows itself (features' `ERASE`), or on a
registered model. A `PROTECT` would block a person's deletion; a `DO_NOTHING` would leave their rows behind, keyed to
nothing. History tables are left out: their keys are copies of the rows'.
