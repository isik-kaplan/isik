# isik docs

## isik.common

- [common/](common/README.md)
  - [utils/](common/utils/README.md) - caching, concurrency, error handling, functional/iterable
    helpers, metaclasses, sentinels, exemptions (opt-outs that say why), string case conversion
  - [config/](common/config/README.md) - typed settings objects built from environment variables
  - [settings/](common/settings/README.md) - settings declared once as class attributes, read from
    environment variables, code, options and questions

## isik.changelog

- [changelog.md](changelog.md) - a project's CHANGELOG.md and RELEASE_NOTES/<lang>.md read, checked and released
  together - standard library only

## isik.cli

- [cli/](cli/README.md) - a `Settings` class's options, environment variables and questions on a click
  command, a check that each setting can be reached all three ways, a generated settings table, and the
  `isik` command - `isik exemptions`, `isik check public_names` (`cli` extra)

Using isik from Django? Its imports all start with `isik.django`, so these are easy to miss and come
up constantly: `first_of`/`not_none`, `with_attrs`, `returns`/`raises`, `Exemption`
([exemptions.md](common/utils/exemptions.md)), `TransformExceptions`.

## isik.sentry

- [sentry/](sentry/README.md) - Sentry-reporting exception suppression helpers (`sentry` extra)

## isik.django

- [django/conf.md](django/conf.md) - `ISIK`, the one setting every part of isik is configured in, and
  `override_isik()` for tests
- [django/public_names.md](django/public_names.md) - the names isik puts on the wire - headers - each a setting,
  and `manage.py public_names` / `isik check public_names` listing which the project left at isik's default
- [django/bounces.md](django/bounces.md) - `Bounce`: an email a server refused - its stage, code and enhanced status,
  whether it counts against the address - and `email_bounced`, sent wherever one is learned
- [django/tabular.md](django/tabular.md) - tables of a model's rows a person exports as CSV: the columns each may
  see, related rows joined or numbered as they choose, formula-safe cells, a preview, and an export task
- [django/sms.md](django/sms.md) - `send_sms()`: SMS sent through a configured sender - console, an outbox
  for tests, Twilio - like Django's email backends (`sms` extra)

## isik.django.apps

The `django` and `drf` extras assume PostgreSQL - see [installing](../README.md#install).

- [django/apps/common/](django/apps/common/README.md) - `BaseModel`, `BaseAdmin`, history
  tracking, ORM helpers, email templates, middleware, skippable validators, and the shared
  model-maker plumbing behind the apps below
- [django/apps/feedback/](django/apps/feedback/README.md) - `votes()`, `bookmarks()`, `notes()`,
  `comments()`: per-host interaction models, built or your own, with query annotations, ranking,
  threads and viewset actions
- [django/apps/tags/](django/apps/tags/README.md) - `tags()`: a per-host tag pool + M2M
  through-table, deduped by name
- [django/apps/accounts/](django/apps/accounts/README.md) - a person deleting their own account: locked at
  once, deleted after a grace period unless they sign back in, then erased or anonymized - history included
- [django/apps/features/](django/apps/features/README.md) - features granted to a holder (a user,
  or an organization) from a ledger, settings the holder chooses within them that staff can force, and effects:
  values that follow from the features held, kept as rows staff tune
- [django/apps/permissions/](django/apps/permissions/README.md) - permissions declared in code, each a
  `where:action:what` name that is also a token's scope: written into `auth_permission` after each `migrate`, and
  answered by `PermissionsBackend` with what each requires, narrowed to a token's scopes
- [django/apps/idempotency/](django/apps/idempotency/README.md) - `IdempotencyMixin`: a retry
  with the same `Idempotency-Key` replays the first response, by reference or from a kept body
- [django/apps/inbound/](django/apps/inbound/README.md) - webhooks a project receives: verified, written
  down once per sender's event id, answered at once, and handed to a handler in a task (`inbound` extra)
- [django/apps/billing/](django/apps/billing/README.md) - store subscriptions as feature grants: a provider's
  webhooks (RevenueCat's, or a backend's own) applied in order, and each subscription as the store last told of it
  (`billing` extra)
- [django/apps/exports/](django/apps/exports/README.md) - a person's data exported for them: a zip of one JSON file
  per registered model, their files, and a page they read - asked by them or staff, downloaded by them alone
- [django/apps/tasks/](django/apps/tasks/README.md) - each run of a project's Celery tasks written down - who started
  it and how, its input with secrets hidden, its progress, result and file - and started, cancelled, run again and
  downloaded by hand as its declaration allows (`tasks` extra)
- [django/apps/scheduling/](django/apps/scheduling/README.md) - scheduled tasks declared in code
  (`isik.django.scheduling`, merged into beat), and staff controls over them: isik's beat scheduler, each task's
  state in a row, and an API pausing, running and rescheduling as each declaration allows (`scheduling` extra)
- [django/apps/notifications/](django/apps/notifications/README.md) - notices written by a trigger in
  the changing transaction, fanned out to the inbox, email, webhooks and phones (`notifications` extra;
  `push` for phones)
- [django/apps/sync/](django/apps/sync/README.md) - offline sync's server: a change log a trigger
  writes in the changing transaction, a per-person feed of it with snapshots, and a batched push through
  each model's own REST view (`sync` extra)
- [django/apps/common/db/richtext.md](django/apps/common/db/richtext.md) - `RichTextField`: an editor's document in a
  JSON column, checked against its schema - Tiptap, ProseMirror - and written to and read from Markdown, its variables
  and the rows it names by reference, with the picker's endpoints (`richtext` extra)
- [django/apps/references/](django/apps/references/README.md) - which rows' rich text names which rows, and what
  naming one does: actions run once, refusing or acting on deleting what's named, drift (`richtext` extra)
- [django/apps/attachments/](django/apps/attachments/README.md) - files a rich text's images show, stored once, which
  rows show which, and a sweep of the unused (`richtext` extra)
- [django/apps/documents/](django/apps/documents/README.md) - documents edited in the database: numbered versions,
  frozen once published, one rich text per language (`richtext` extra)
- [django/apps/templated_fields/](django/apps/templated_fields/README.md) - model fields storing
  a sandboxed Jinja template, rendered on demand against a caller-supplied context

## isik.django.drf

- [django/drf/](django/drf/README.md) - Django REST Framework helpers: error translation,
  filters, pagination, permissions, ad hoc schema builders, plus serializer/viewset mixins
- [django/drf/viewsets/preconditions.md](django/drf/viewsets/preconditions.md) - `PreconditionMixin`:
  `ETag` / `If-Match`, so a write made against an older version is refused with 412

## isik.django.celery

- [django/celery/](django/celery/README.md) - `HistoryContextTask`: a task's history rows name
  whoever caused it (`celery` extra)

## isik.django.http_exceptions

- [django/http_exceptions/](django/http_exceptions/README.md) - raise an HTTP status directly
  from anywhere instead of threading `Response`s back up the call stack

## Naming

- [naming.md](naming.md) - the rules isik's names follow: words spelled out, acronyms in capitals,
  American spelling, purpose over construction

## Primary keys

- [primary-keys.md](primary-keys.md) - every key isik has is a UUID called `id` from `new_primary_key()`
  (uuid7 unless `ISIK["DJANGO"]["PRIMARY_KEY"]` says otherwise), and a key to a row stores its UUID

## Translations

- [translations.md](translations.md) - every user-facing string is translatable, through Django's
  catalogs or stdlib gettext; `isik/locale/isik.pot` lists them all

## Everything else

- `isik/_internal/` - private helpers, not public API (mentioned inline where used, e.g.
  [sentry/README.md](sentry/README.md))
- `isik/django/apps/*/apps.py` - plain Django `AppConfig` boilerplate, not documented separately
