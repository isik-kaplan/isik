# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.93.0] - 2027-01-01

### Upgrading

- Migrations: `isik_references` 0002 and `isik_attachments` 0003. A use names its row's model by `holder_label` - its
  lower-case `app_label.model` - in place of `holder_type`, a key to `ContentType`; a reference's use names its saver
  by `named_by_id`, the user's primary key as text, in place of `named_by`, a key to the user model. isik's
  migrations copy what the old columns held. Migrating back past them is refused - the old keys can't come back.
- **A project owning `AttachmentUse` or `ReferenceUse` edits the migration makemigrations writes.** makemigrations
  asks for a default for `holder_label`; whatever is typed is what every existing use gets unless the copy runs. Order
  its operations as isik's `isik_references` 0002 does - for a reference use:

  ```python
  from isik.django.apps.common.db.upgrading import CopyHolderLabels, CopyNamedBy

  operations = [
      # makemigrations' RemoveTrigger and RemoveConstraint first, as it writes them.
      migrations.AddField("referenceuse", "holder_label", models.CharField(...), preserve_default=False),
      migrations.AddField("referenceuse", "named_by_text", models.CharField(...)),   # named_by_id's field, renamed
      CopyHolderLabels("referenceuse"),
      migrations.RemoveField("referenceuse", "holder_type"),
      CopyNamedBy("referenceuse", into="named_by_text"),
      migrations.RemoveField("referenceuse", "named_by"),
      migrations.RenameField("referenceuse", "named_by_text", "named_by_id"),
      # makemigrations' AddTrigger and AddConstraint last.
  ]
  ```

  An attachment use takes the `holder_label` lines alone. The two operations work in SQL on the table the state
  names, never rendering a state's models, skip a model swapped for another, and ask the project's routers.
- Code reading `use.holder_type` or `use.named_by` reads `use.holder_label` - `label_of()` writes one, `model_of()`
  reads one - and `use.named_by_id`.

### Added

- `reference_use_drift(holders=..., uses=...)` - the rows it walks, models or querysets, and the uses it compares
  with them.
- `isik.django.apps.common.db.upgrading` - `CopyHolderLabels` and `CopyNamedBy`, migration operations in SQL that
  never render a state's models.

### Fixed

- A reference found through a viewset is asked with what middleware set on the asking request - a tenant, a session -
  where it was asked with its address and headers alone; its own method, query and body stay the search's.
- Reading a rich text back through the API asks each reference's viewset with the asking request's `auth` and
  attributes, as writing one does: `resolve_page()`, `resolved_references()` - the field's too - and `Reference.visible()` take `auth=`
  and `base=`. A `visible()` of a project's own takes them too.
- An attachment shown by a model no longer installed no longer keeps it in a library.
- Each of a field's refusals of the attachments it shows carries the code `attachment` - the code given was dropped,
  Django keeping none for a list of messages.
- A reference's search is asked as the user given it, not a test client's forced login the asking request carried.

### Documentation

- The sync README: a namespaced cursor guards a client's pulls, not its pushes - a client syncing more than one
  namespace keeps a local database for each.

### Changed

- The uses of attachments and references are plain columns - no key to `ContentType` or the user model - so they may
  live in another schema than the rows they're of. `holders_of()` resolves a holder by its label.

## [0.92.0] - 2027-01-01

### Upgrading

- Scheduling's `WRITABLE` hook is called `(task, row)` now - see Changed.

### Added

- Rich text references: `ISIK['DJANGO']['RICHTEXT']['REFERENCES_WHERE'](row)` and `REFERENCES_ENTER(where)` -
  where a row's references' rows are read, and the context manager reading there. Reading, saving, freezing and the
  actions enter the holding row's where, a page read once per where; `TargetsGone`, raised entering one, reads its
  rows as gone. `isik.E037` checks the two.
- References: `ISIK['DJANGO']['REFERENCES']['USE_FIELDS'](row)` - the project's own fields of each use a row's text
  writes.
- Sync: `CURSOR_NAMESPACE(request)`, the namespace a cursor is signed in - one made in another is expired - and
  `SYNCED_HERE(request, synced)`, whether a synced model syncs for a request: left out of its feed, and
  `sync_model_unknown` to a push. `isik.E027` checks both.

### Fixed

- Rich text: `from_markdown()` reads a paragraph with a schema that has no image node - it looked one up for every
  paragraph; an image in the Markdown is still refused.

### Changed

- Scheduling: `WRITABLE` is called `(task, row)` - the state row being changed or listed, its partition
  `row.partition` - in place of `(task, partition)`. The state functions ask it of the row locked for the change,
  inside its transaction, so a row the refused change created goes with it; the API's listing passes the row it
  holds, so a hook reading the row reads it once.

## [0.91.0] - 2026-12-31

### Added

- Tasks: `ISIK['DJANGO']['TASKS']['MAY_CANCEL_IF']`, a hook `(run, user) -> bool` asked once a person may cancel a
  run - by `may_cancel`/`MAY_CANCEL`, or as its starter - of a superuser and the starter too. False refuses the
  cancel with `cancel_refused` and leaves `"cancel"` out of the run's `may`.

## [0.90.0] - 2026-12-29

### Upgrading

- Migrations: `AbstractSubscription.store` is a new column, and `AbstractScheduledTaskState` gains `partition` with
  `name` unique per partition in place of alone - run `makemigrations` for a project owning either model. isik's own
  `ScheduledTaskState` migrates with `isik_scheduling` 0004. The constraint takes Postgres 15 or newer.
- `apply()` returns the subscription it changed, or None, in place of a bool; a transfer returns the subscriptions it
  moved.

### Added

- Billing: an event naming no reference is about the holder's subscription to its product - a new one's reference
  `"<holder's key>:<product>"` - or, naming no product, the holder's only subscription; an empty reference is never
  looked up.
- Billing: `BillingEvent.at` may be None - the event then happened when the inbound event was received:
  `apply(event, *, source, received_at=None)`, and the handler passes the inbound event's `received_at`. RevenueCat's
  event without `event_timestamp_ms` is one.
- Billing: a granting event arriving once its `expires_at` + `LEEWAY` has passed is applied as `expired`.
- Billing: `AbstractSubscription.store` and `BillingEvent.store`, the store that sold it - RevenueCat's `store`. An
  event naming none keeps the stored one.
- Billing: `ISIK['DJANGO']['BILLING']['PRODUCTS']`, `{product: [features]}`, the features an event naming no
  entitlements grants; `isik.E035` checks them.
- Billing: `BillingBackend.period(event)`, the subscription's period - PERIODS' for its product by default.
- `ignore_triggers(*uris)` (`isik.django.apps.common.db`): `pgtrigger.ignore()` around a savepoint of its own.
- Scheduled tasks per partition: `AbstractScheduledTaskState.partition` (null deployment-wide; one row per task and
  partition), and `ISIK['DJANGO']['SCHEDULING']`'s `PARTITIONS` (the partitions a task runs in), `EFFECTIVE_STATE`
  (what beat runs it as in one) and `WRITABLE` (whether staff may change its row there) hooks. Beat runs an entry per
  task and partition, sent with `PARTITION_HEADER`, which `partition_of()` reads; a run is written to its partition's
  row. The state functions take `partition=`; `ScheduledTaskViewSet.scheduling_partition()` scopes the API to one,
  answering each task's `partition` and `writable`. `forget_partition()` deletes a partition's rows.
  `scheduled_task(scope=...)` carries anything the hooks read.

### Fixed

- A write isik makes past a trigger - erasing an account's rows and history, pruning sync log entries, attempts and
  notices, sweeping task runs, syncing permission rows, `allow_truncate()` - that another trigger refuses raises that
  trigger's error and leaves the transaction usable, where it ended in "current transaction is aborted".

## [0.89.0] - 2026-12-29

### Added

- `EncryptedField` (`isik.django.apps.common.fields`, extra `isik[encrypted]`): text stored enciphered with Fernet,
  prefixed `fernet:`, and read back in the clear. A value without the prefix reads as it stands. Keys are
  `ISIK['DJANGO']['ENCRYPTION']['KEYS']`: the first enciphers, every one deciphers. Without a key it refuses to store
  a value, unless `plaintext_without_a_key=True`. `encipher()`/`decipher()` beside it, and `RefusePlaintext`, a
  trigger refusing a value reaching the column in the clear.
- `track_events(hashed=[...])`/`track_history(hashed=...)`: the events keep a keyed digest of each named column in
  place of its value (HMAC-SHA256 of table, column, row and value, computed by a trigger on the event table), so the
  history shows that it changed and never what it was. The key is `ISIK['DJANGO']['HISTORY']['DIGEST_KEY']`, set on
  every connection as `isik.history_key` bound on the server; `set_history_key(connection, local=True)` sets it for a
  transaction behind a transaction pooler. A write its history can't key is refused, and `isik.E039` reports a hashed
  history without the key. `generic_history_serializer()` lists a hashed column's change as `[None, None]` and never
  shows it. `history_digest()` is the digest of a value.
- `forget_history_classes(*view_classes)`: a `HistoryMixin` view builds its history filterset and serializer again
  when next read - for a test run, so each test runs a `default_history_filters()` override itself.

## [0.88.1] - 2026-12-29

### Fixed

- Making a `TabularMixin` view describes its `columns/` and `preview/` alone, reading nothing else of the class: a
  history view's filters, which a project's `default_history_filters()` builds, aren't built while the class is made.

## [0.88.0] - 2026-12-29

### Changed

- `history_also`'s `part` filter takes several streams (`?part=items&part=labels`), and one keeps working. A history
  filter that's a `MultipleChoiceFilter` is described in the schema as an array of its choices, exploded.

## [0.87.1] - 2026-12-28

### Fixed

- Deleting an account erases a row's history wherever it's kept: an event model tracking a proxy of the row's model
  (`@track_history()` over another app's model) is erased and anonymized with the model's own.
- Deleting an account erases the history naming the person of a row no longer theirs, either deleted before or
  someone else's now. It's found by the event table's copy of the key the deletion follows: a registered model's key
  or `via`, and in `Erase` each CASCADE key to the user model. `Anonymize` keeps the history of the rows it keeps,
  with their fields set.

## [0.87.0] - 2026-12-28

### Added

- A partition's narrowings of the kinds' policies: a swappable kind narrowing model
  (`ISIK_NOTIFICATIONS_KIND_NARROWING_MODEL`, `AbstractKindNarrowing`, isik's `KindNarrowing`) lowers a kind on a
  channel for everyone in the partition, never below mandatory and never above the kind's own. `narrow()` sets one,
  `effective_channels()` and `narrowings()` read them, and `KindNarrowingViewSet` serves them. The fan-out, the
  preferences, subscribing, the endpoints' `inert_kinds` and `VariantGuard` all read the policies through them.

### Migrations

- `isik_notifications_audience` 0007 makes the kind narrowing table and rewrites `VariantGuard` on the
  subscription and endpoint kind tables. A project owning its subscription or endpoint kind model makes a
  migration for its rewritten trigger; one owning the narrowing model makes its table.

## [0.86.1] - 2026-12-28

### Fixed

- `generic_history_serializer()` no longer crashes on a field built around another one, such as the `ListField` a
  `ModelSerializer` gives an `ArrayField`: the history's copy of the field gets a child field of its own.

## [0.86.0] - 2026-12-28

### Added

- Webhook versions (`isik.django.apps.notifications.versions`): every webhook body carries `version`, and each
  endpoint keeps the version it's on until its owner moves it. A project raises the version with
  `webhook_change(N, note=, down={kind: f(data, variant)})`, each step turning a kind's data into the version
  before's; a delivery is made at its endpoint's version and sent at it on every attempt, its `data` and `previous`
  stepped down. `retire_webhook_versions(below=)` retires the oldest, `raise_endpoint_versions(to)` moves endpoints
  up in a data migration, and `isik.E014` refuses a repeat, a gap, or a step down that can't run.
  `EndpointViewSet` shows and moves an endpoint's `webhook_version`, and lists the versions kept at `GET versions/`.
  **Migration:** `webhook_version` on the endpoint and webhook delivery models - existing rows get 1 (`db_default`), and
  the endpoint model's `updated_at` trigger is rewritten to cover it. A project with its own endpoint or webhook
  delivery model runs `makemigrations`.
- `DeclaredOrderingFilter` names a view's `ordering` terms in its schema - each of its `ordering_fields` and
  `declared_ordering` keys, and each one's "-" form - as an enum, so a generated client refuses another. A view
  whose `ordering_fields` isn't a list keeps a plain string; the view still takes several comma-separated terms.
- Mail reports (`isik.django.apps.inbound.mail_reports`): a mail server's reports of mail it couldn't deliver, read
  by the adapter `ISIK['DJANGO']['INBOUND']['BOUNCE_ADAPTER']` names - a built-in's name (`stalwart`) or a
  `MailReports` subclass's dotted path - verified with `BOUNCE_WEBHOOK_KEY`, read as each report comes (unset, every
  one refused), and received at one view, `mail_reports.receive`. The source keeps a payload until it's handled and
  handles every type, a report holding no bounce dropped. `isik.E028` refuses an adapter it can't find.
- `Bounce.reported`: a mail server's report after it took the email, not a refusal heard while sending it.

### Removed

- `stalwart.declare_stalwart_source()` and `stalwart.bounced`: set `BOUNCE_ADAPTER` to `"stalwart"` and mount
  `mail_reports.receive`. `stalwart.bounces_of()` stays, its bounces `reported`.

## [0.85.0] - 2026-12-27

### Added

- A task run's `partition` in `TaskRunSerializer`, read-only - null where `PARTITION` gave none.
- `done_or_nothing(found)` in `isik.django.apps.tasks.declarations`: a count, a tuple of counts or a dict of them as
  it is where any is non-zero, else `NOTHING_DONE`.

### Changed

- The rest of isik's scheduled tasks return `NOTHING_DONE` when they find nothing to do: `isik.inbound.work`,
  `isik.exports.sweep`, `isik.features.sweep` and `isik.accounts.sweep_deletions`.

## [0.84.0] - 2026-12-27

### Changed

- The notifications' scheduled tasks return `NOTHING_DONE` when they find nothing to do, so a task logged
  `Log.WHEN_USEFUL` writes down only the ticks that did something: `isik.notifications.fan_out`, `prune_attempts`
  and `prune_notices` when their count is 0, and `reap_stranded` when each of its counts is 0.

## [0.83.0] - 2026-12-27

### Added

- Permission requirements: `all_of()` and `any_of()` in `isik.django.permissions`, nested as far as needed -
  `held_by(user)`, `missing(user)` in the shape declared, `as_data()` naming each permission with its title.
  `django_permission()` takes one whole, and `required_by(permission, view=None)` reads one off a DRF permission
  tree, `&` all of and `|` any of - a permission's own `required`, and an `actions=` guard's predicate on its
  actions. A member said twice is said once.
- A refused request's `missing` permissions (`MissingPermissionsMixin`, on `BaseViewSet`): what the check that
  refused it requires and the caller lacks, `all_of` and `any_of` kept apart - shown to whom
  `ISIK['DJANGO']['DRF']['SHOWS_MISSING_PERMISSIONS']` says. The schema names each operation's in `x-permissions`.
- Bounces (`isik.django.bounces`): `Bounce` - address, stage, code, enhanced status, text, permanent, when, sender,
  hostname, and `against_address` for a recipient's permanent refusal alone - and the `email_bounced` signal.
- Inbound: `declare_source(events=)` for a sender posting many events in one request, each written down as its own
  and all of them or none; `BodySignature` (an HMAC-SHA256 of the body, hex or base64); `content_id()`, an event's
  id out of its content.
- `declare_stalwart_source()`: Stalwart's webhooks, each permanent failure (`delivery.dsn-perm-fail`, one per
  recipient) sent as `email_bounced` with its stage, code and enhanced status.
- The tasks app (`isik.django.apps.tasks`, the `tasks` extra): each run of a Celery task written down as its
  declaration's `Log` says - `ALWAYS`, `WHEN_USEFUL` (not a run returning `NOTHING_DONE`), `FAILURES`, `NEVER` - with
  who started it and who acted as them, how (`via`: a schedule, a task, a request, code, or what the project names),
  its partition, its input by argument with `secret` ones hidden, progress, result or error, attempts and a file.
  `declare_task()` and `adopt_task()` with `may_start` (a superuser holds it), `may_start_if` and `one_at_a_time`
  (a superuser too), `may_see`, `may_cancel`, `may_download` (`STARTER_ONLY` by default), `may_configure` within
  `log_choices` and the periods' bounds unless `locked`, `keep_runs_for`, `keep_files_for`, `keep_run_forever`,
  `on_done` and `on_failed`; `MAY_SEE`, `MAY_CANCEL` and `MAY_CONFIGURE` where a declaration names none;
  `one_at_a_time` `EVERYWHERE`, `PER_PERSON` or per argument names. A secret's value is hidden wherever it shows
  in a result or error, and a task nobody declared keeps its result hidden. `start(by=, impersonator=,
  keep_files_for=)` holds the rules and `start_as_system()` none; `cancel()`, `run_again()`, `may_do()`,
  `progress()` (raising `Cancelled`), `attach_file(keep_for=)`, and `forget_person()` on `account_deleted` with a
  `FORGET` hook. The database holds the rules: runs deleted by the clean-up alone, never one kept forever, a
  finished run's record kept as it ended. `TaskViewSet`, `TaskRunViewSet`; `isik.tasks.clean_up` and
  `isik.tasks.sweep`, with no schedule of isik's; `isik.E038` (`Check.TASKS`). The project owns both models:
  `ISIK['DJANGO']['TASKS']`. Its API is typed for drf-spectacular - a task, a run with what the caller `may` do to
  it and its `parent_id`, the start and PATCH bodies, a binary download - and its writes to one object say why they
  ask no `If-Match`; `TaskLogEnum` and `TaskRunActionEnum` among `enum_name_overrides()`' names.
- Tabular exports (`isik.django.tabular`): `declare_table()` of `Column`s and `Related` ones, each column's
  `may_see`; the exporting person chooses the columns, a related column's fields by their own keys
  (`labellings.name`), and each related one joined or numbered - numbered as wide as the rows need, up to `most`,
  and a column of the rest where a row has more; `main` naming the field that names a related row. Every cell formula-safe, a phone number left as it is; values
  written by `render_value()` or a column's `render`. `Table.preview()` with the export's `total`,
  `Table.write_csv()` telling its progress; `table_task()` writing to a temporary file a chunk at a time, in
  `language(user)`, kept as `filename` or `filename(run)`, its result `{"rows", "columns"}`. `TabularMixin`
  (`isik.django.tabular_drf`): `columns/` and `preview/` on a list viewset, typed under its own name;
  `viewset_rows()` reading an export's rows through that viewset, as its starter.

### Changed

- A task sent from inside a running `HistoryContextTask` carries that run's cause on, where it was sent as the
  system's.
- `guarding(code=)`; an `actions=` guard without `message=` or `code=` tells its predicate's own, read as it refuses.
- An email a server refuses (`SMTPRecipientsRefused`, `SMTPSenderRefused`, `SMTPDataError`) is a bounce in the
  email channel and `record_email()`: a 5xx fails the delivery for good where it was tried again, the attempt
  keeping the bounces in its `response` and the code as its `status_code`. `Outcome` gains `bounces`.

## [0.82.0] - 2026-12-26

### Added

- Typed references: `Typed(pattern, field=)` or `Typed(pattern, find=)` as a `Reference`'s `typed` - or a field's own,
  `Referenced(kind, typed=)` - a pattern a writer types whole, `ORD-1042`, to name a row without a pick. Held to what
  Python and JavaScript read alike and match in linear time: literals, classes, alternation, groups and repeats, each
  choice decided by the next character; `typed.javascript` is the pattern rewritten for `new RegExp(..., "u")`.
- `POST references/typed/?field=` with `{"texts": [...]}` - each text naming one row the writer may find, at most the
  viewset's `typed_limit`, which a project sets. `GET references/` gives each kind's `typed` patterns.
- `isik.changelog.problems(..., version=None)` - a project not released yet: [Unreleased] and no release in every
  file, the rest checked the same; once a release is dated, the version is named.
- Each filter in `GET references/` gives its `type` (`ReferenceFilterType`: `"choice"`, `"boolean"`, `"text"`),
  whether it takes `multiple` values, and a choice's own `choices` - null for a choice of rows.
- `enum_name_overrides()` names isik's own enums too: `ReferenceFilterTypeEnum` and `SyncPushMethodEnum`.
- `SyncViewSet`'s actions are typed in the schema - `SyncCapabilities`, `SyncChanges`, `SyncPush`, `SyncPushEntry`,
  `SyncPushResult(s)`, `SyncPushLimits`, `SyncPushTooLarge`, `SyncRefusal` - generated with no warning.
- `AbstractIdempotencyClaimWithBody` keeps the first answer's `ETag` (a new `etag` column - a project's own claim
  model on it needs a migration), sent again on a replay.
- `ReferenceViewSet` carries `IdempotencyMixin`, its `typed` action exempt as isik's own - it writes nothing - so
  `isik.E005` passes a project routing it.

### Changed

- `writer_filters()` gives each filter's terms, `{"label", "type", "multiple", "choices"}`, not its label alone.
- `x-sync` is written for every synced model whose rows are read one at a time, not only those a device creates -
  its `path` the collection the row sits under.
- `isik.E027` asks a viewset for `ClientPrimaryKeyMixin` only where it creates rows.

### Fixed

- A pushed entry its viewset has no action for is answered `405 {"code": "sync_action_not_allowed"}`, not a 500 a
  device retries forever.
- `SyncViewSet.push` passes `isik.E005`: it carries `IdempotencyMixin`, push exempt as isik's own - each entry
  carries its own key.
- A replayed answer carries the `ETag` the row has: a replay by reference reads the row's current version, a kept
  body its first one.

## [0.81.0] - 2026-12-25

### Added

- Staff setting a notice kind's channel policies: `notifies()`/`declare_kind()` take `admin_may_set={channel:
  [Policy, ...]}` - a channel left out, one `CHANNELS` doesn't turn on and one `CHANNEL_FORCED` forces are locked.
  `allowed_policies()`, `set_channel_policy()` and `clear_channel_policy()` (`isik.django.apps.notifications.sync`).
  The kind's row keeps staff's choices in a new column, `admin_channels`, and its `channels` is the policy in
  effect, which every reader follows and a migrate keeps. `manage.py notices` shows `admin_may_set` and
  `set_by_staff`.
- `resolve_page([(field, row), ...], reader)` - many rows' references read together, each kind found and checked
  once.

### Changed

- A serializer list reads its rows' references together: two queries for each kind on the page, not for each row.
- `channels`' `db_comment` on the notice kind's row says it holds the policy in effect. On Postgres that's an
  `ALTER` of the column, which a trigger with a `WHEN` naming it refuses - the migration drops and recreates isik's
  own history triggers around it.

## [0.80.0] - 2026-12-25

### Added

- References in rich text (`isik.django.apps.common.db.richtext.references`): a document names rows of registered
  models, each an inline `reference` node of kind, id, show and last known text.
  - `@referenceable(kind, label=)` registers a `Reference`: `model`, `queryset(user)` or `viewset` (its `list` asked
    as the writer, `initial()` and all but its throttles), fixed `filters`, `search`, `shows` (`Show`, `Link`),
    `mention` (`Mention`), `hidden_text`, `visible()` or `visible_to()`, `resolve()`, `text()` and `hint()`.
    `ISIK['DJANGO']['RICHTEXT']['REFERENCES']` names the module registering them.
  - `RichTextField(references=[...])` takes kinds, `Referenced(kind, mention=, filters=, narrow=)` or
    `EVERY_REFERENCE`.
  - Saving through `RichTextSerializerField` (or `prepared_value()`) refuses naming a row the writer may not find,
    checking only what's new, and writes each text from its row. Refusals carry kind and id: `reference_not_found`,
    `unknown_kind`, `unknown_show`, `invalid_reference`.
  - Frozen shows keep their text and address in the companion column's `"references"`; one with nothing to show yet
    refuses the save with `nothing_to_freeze`.
  - Readers get `resolved_references(row, reader)` - and `RichTextReferencesField` - a row they may not see as its
    last known text or `hidden_text`, never linked; the document they're sent reads the same.
  - `ReferenceViewSet` gives the picker its kinds, a paged search per kind with each kind's filters, and one row's
    shows.
  - Markdown writes a reference as its text, linked for readers, or `[text](ref:kind/id#show)` for the round trip.
  - `isik.E037` and `isik.W011` (`Check.REFERENCES`).
  - `Reference.matching(rows, q)` - how its rows are searched, by default `search`'s fields.
  - `RichTextField(language=)` - a function of the row giving the language its shows are worked out in, as it saves,
    freezes and is read.
  - `ReferenceViewSet`'s answers are typed in the OpenAPI schema (`ReferenceKind`, `ReferenceSearch`,
    `ReferenceTarget` and their parts).
- `isik.django.apps.references`: which rows' rich text names which rows, in a swappable `ReferenceUse`
  (`AbstractReferenceUse`, `ISIK['DJANGO']['REFERENCES']['USE_MODEL']`) written as each is saved - a reference no
  longer named marked removed, never deleted while its row is there.
  - A reference's actions, `when_referenced(target, by)` and `when_no_longer_referenced(target, by)`, run after the
    commit, once each - `when` (`Moment.SAVE`, `Moment.SNAPSHOT`, a function of the row) and `act_again` say when -
    with the signals `referenced` and `no_longer_referenced`. `by` is `By(row, field, user)`; `acting(user)` says
    who, and `RichTextModelSerializerMixin.save()` acts as the asking user.
  - `on_delete` - `OnDelete.KEEP`, `OnDelete.REFUSE` or a function - for deleting a row a text names, not counting a
    text deleted with it.
  - `uses_of(target)`, `uses_in(row)`, `holders_of(uses)`, and `reference_use_drift(repair=, limit=)`.

### Changed

- `Format.to_markdown()` takes `references=` and `round_trip=`; `render_markdown()` and `render_text()` take a
  `reader`.
- isik's `exception_handler` gives an item a field coded itself - `{"message", "code", ...}`, a reference's refusal -
  as it is, rather than coding each of its values.

## [0.79.0] - 2026-12-23

### Added

- Exports (`isik.django.apps.exports`): a person's data exported for them, as a zip of one JSON file per registered
  model, their files, and an HTML page they read.
  - Asked by them or by staff (`request_export(user, asked_by=)`). `ExportRefused` says `"in_progress"` or
    `"too_soon"` and when to ask again.
  - Written by the task `isik.exports.build`, then announced by `export_ready` or `export_failed`.
  - Downloaded by the person alone, through `views.download` or `may_download()`.
  - Swept by the scheduled task `isik.exports.sweep`, which the project gives a schedule. The sweep fails an export
    queued or building past `GIVE_UP_AFTER`, so a lost task doesn't block anyone. A zip it can't delete is retried
    at the next sweep.
  - `by_staff` records that staff asked, and stays when `asked_by`'s account is deleted.
  - Models are registered with `exported()`. Secrets are left out unless named, and other people are never named.
  - The backend is `backends.Zip`, or a subclass adding `extra_files()` and its own page.
  - Configured in `ISIK['DJANGO']['EXPORTS']`: `MODEL`, `STORAGE`, `EVERY`, `KEEP_FOR`, `GIVE_UP_AFTER`, `BACKEND`,
    `EXPORTED` and `SECRET_FIELDS`. The periods may be callables or their dotted paths.
  - `isik.E036` (`Check.EXPORTS`) holds every model keyed to the user model to be registered.
- `erasure(..., rows=f(user))` finds a person's rows without a key to them.

### Changed

- Deleting an account deletes the person's notification deliveries, under `Erase` and `Anonymize` alike:
  - those whose email, inbox or push row names them by id;
  - emails to their address that name nobody.

  Each goes whole, with its attempts. The person's exports go with their zips. A row a protection refuses to delete,
  such as an append-only delivery attempt, is deleted anyway.

## [0.78.0] - 2026-12-23

### Added

- `ISIK['DJANGO']['ACCOUNTS']['DELETION_AFTER']` may be a callable taking nothing and answering a timedelta, or its
  dotted path, asked at each `request_deletion()` - for a grace period kept where staff can change it. An answer
  that isn't a timedelta of none or more raises `ImproperlyConfigured` and asks for nothing. `isik.E029` checks the
  path imports and never calls it.

## [0.77.0] - 2026-12-22

### Added

- Feature effects (`isik.django.apps.features.effects`): values that follow from the features a holder holds, kept as
  rows staff edit. A project's `AbstractFeatureEffect` subclass declares its columns with
  `effect_field(field, baseline=, combine=)`. A holder's plans combine per column (`Combine.MAX`, `MIN`, `ANY`,
  `UNION`), the baseline fills what none sets, and add-ons (`declare_feature(..., adds=True)`) add on top. Read with
  `for_holder()`, `for_feature()`, `summary()`, `summary_for()` and `unlocks_anything()`; served by
  `FeatureEffectViewSet` and `FeatureSummaryViewSet`, whose permission classes are the project's.
- `declare_feature(..., unlocks=[...])` labels what a feature unlocks in code alone, for its summary.
- A view's `schema_single_actions` names the GET actions that answer with one object - an action called `list`
  that drf-spectacular would otherwise publish as an array. `FeatureEffectViewSet` names its `list`.

### Changed

- `isik.E017` counts an add-on, a feature declaring `unlocks`, and - once the project has an effect - every feature
  as doing something.

### Fixed

- The sync feed's watermark places an open transaction in this database by pg_stat_activity and pg_prepared_xacts,
  read after the snapshot, rather than leaving out those placed elsewhere: a transaction of another database on the
  same server that ended while the watermark was read held the feed back for that request.

## [0.76.0] - 2026-12-21

### Added

- `isik.changelog` (standard library only, no extra): a project's CHANGELOG.md, in Keep a Changelog's form, and
  its user-facing RELEASE_NOTES/<lang>.md files, read, checked and released together. `parse()` and
  `parse_notes()` read them, refusing anything out of shape with a `ChangelogError` naming its file and line;
  `shown_notes()` gives the released notes as plain text; `store_text()` gives a release's notes as an app store
  takes them. `problems(changelog_text, notes_texts, version)` lists everything wrong with releasing `version`:
  each file parses, its newest release is `version` listing something, every notes file lists CHANGELOG.md's
  releases on its dates, and no release's store text runs over `STORE_LIMIT`. `release_all()` moves every file's
  [Unreleased] under the version, leaving a fresh [Unreleased] above it and the rest of the text as it was.

### Changed

- `grant()` and `settle()` on a declared feature whose row isn't there yet - before `migrate` mirrors it - raise
  `GrantRefused` saying to run migrate, not the database's error.

## [0.75.0] - 2026-12-20

### Added

- `isik.django.apps.billing` (`billing` extra): store subscriptions as feature grants. A `BillingBackend`,
  `ISIK['DJANGO']['BILLING']['BACKEND']`, reads its provider's webhooks - received through the inbound app - as
  `BillingEvent`s; `apply()` settles the holder's grants of the features `ENTITLEMENTS` maps the event's
  entitlements to, until the store's expiry plus `LEEWAY`, under the subscription's reference, revokes them on
  expiry and refund, moves them on a transfer, and ignores an event older than the last applied to its
  subscription. `RevenueCat` is the first backend. The project's `AbstractSubscription` model shows each
  subscription as the store last told of it; `has_renewing_subscription(holder)` says whether one still charges.
  `isik.E035` (`Check.BILLING`) checks the setting.
- `features.operations.settle(holder, feature, *, source, reference, expires_at)`: one grant per source and
  reference whose end moves - a revoke and a new grant in one transaction, telling only what moved.

### Fixed

- `grant()` wrote the feature's key and its start as SQL expressions, so a project's grant model running
  `full_clean()` as it's saved refused every grant. It reads both first, in one query, and hands the model values.

## [0.74.0] - 2026-12-20

### Added

- APNs keys per environment: `PUSH['APNS']['KEYS']` = `{"production": {KEY_ID, KEY}, "sandbox": {KEY_ID, KEY}}`,
  either left out at will, in place of the one `KEY_ID` and `KEY`. Each push is signed with its device's
  environment's key, as it already goes to that environment's host - a topic-specific key is Apple's for one
  environment. A push to a device whose environment has no key fails for good, the device kept active.
  `apns_key(config, environment)` picks it; `apns_token()` takes the key beside the config.
- `isik.E014` refuses `KEYS` beside `KEY_ID` or `KEY`, `KEYS` holding no key, an environment it doesn't know, and a
  key missing `KEY_ID` or `KEY`.

## [0.73.0] - 2026-12-20

### Added

- `ISIK['DJANGO']['SCHEDULING']['HEARTBEAT']`: a path isik's beat scheduler touches after each tick, so a container's
  healthcheck reads beat's liveness from the file's age.

### Fixed

- A project's subclass of isik's `Scheduler`, named by `CELERY_BEAT_SCHEDULER` by path or as the class, is isik's
  scheduler: `merge_beat_schedule()` merged the declarations into the Celery app's beat schedule beside it, and the
  scheduler then refused to start. `uses_isiks_scheduler()` checks the class, not its path.

## [0.72.0] - 2026-12-17

### Added

- `GET devices/web-push-key/` on `DeviceViewSet`: `{vapid_public_key}`, the key a browser subscribes to push with -
  `null` without `PUSH['WEB']` - so a frontend reads it rather than keeps a copy.
- `POST devices/forget/` on `DeviceViewSet`: `{platform, token}` forgets the caller's device with that token - at
  sign-out in a browser, whose subscription gives its endpoint and not its id. `204` whether there was one or not;
  another's device is left be. `forget_device(user, platform, token)` does it from code.

## [0.71.0] - 2026-12-14

### Added

- Web push: browsers as a third push platform beside APNs and FCM. `Platform.WEB`; a browser registers its push
  subscription as a device - its endpoint as the `token`, with its `p256dh` and `auth` keys - through
  `register_device()` or `DeviceViewSet`, refused with `DeviceRefused` unless it is one. A web push is encrypted to
  the subscription's keys (RFC 8291) and signed with `PUSH['WEB']`'s VAPID key (RFC 8292), whose public half is
  `vapid_public_key()`. It goes out through the webhook guard - public addresses only, no redirects. A push service
  answering 404 or 410 deactivates the device; 401 or 403 fails the delivery and leaves the device be.
- `AbstractDevice.p256dh` and `.auth`, and a check constraint holding a web device to both
  (`isik_notifications_audience.0005_web_push`). A project owning its device model makes a migration.
- `isik.E014` refuses `PUSH['WEB']` missing `VAPID_KEY` or `SUBJECT`, or a `VAPID_KEY` that isn't a P-256 key.

## [0.70.0] - 2026-12-12

### Added

- `isik.django.apps.permissions` (label `isik_permissions`): permissions declared in code. A `PermissionDeclaration` is its
  name, `where:action:what` - a `str`, equal to the same token scope - with a `label`, `delegatable`, `unattended`
  (published, read by nothing), `requires` and `realms`; a `PermissionDeclarations` class collects them, and a `PermissionVocabulary`
  reads them by name, refusing a malformed or repeated name and a `requires` declared nowhere or in fewer realms -
  `closure()`, `delegatable()`, `not_delegatable()`, `for_realm()`, `module_of()`. Installed, the app stops Django
  writing its own permissions and writes the declared ones into `auth_permission` after each `migrate`, under
  `auth.Permission`'s own content type: missing rows made, labels updated, stale rows deleted inside
  `DELETING_STALE` - or a project calls `disconnect_default_permissions()` and `sync_permissions()` itself.
  `rows_named()` and `names_of()` grant and read them. `PermissionsBackend` answers them by name, authenticating
  nobody: what a person and their groups are granted, closed over `requires`, meeting the closure of a token's
  `scopes(user)` where set; a superuser every row written; nothing of an object; cached per realm (`cache_realm()`)
  and narrowing. `ISIK['DJANGO']['PERMISSIONS']` - `DECLARATIONS`, `DELETING_STALE` - checked by `isik.E034`
  (`Check.PERMISSIONS`).

## [0.69.0] - 2026-12-11

### Fixed

- `EndpointViewSet` lists endpoints in a fixed number of queries: it prefetches each endpoint's kinds, and
  `endpoint_serializer` reads them from the prefetch where the queryset carries one, querying an endpoint's own
  only where it doesn't. `endpoint_kinds_prefetches()` gives the prefetch, for a `get_queryset()` or a view of a
  project's own.
- `AttachmentUse`'s index on `attachment` is named after its table, `<table>_shown`, fitted inside the 30
  characters an index name may have: `%(app_label)s_%(class)s_shown` outgrew it - isik's own
  `isik_attachments_attachmentuse_shown`, and a project's in an app labelled `attachments` - refused by
  `models.E034` as `migrate` checks the models. Each concrete `AttachmentUse` is given it, as the notification
  ledger's models are theirs; a project's gets the rename from `makemigrations`, isik's own's is
  `isik_attachments` 0002 (`isik_attachment_use_shown`).

## [0.68.0] - 2026-12-08

### Added

- Document versioning schemes, `isik.django.apps.documents.versioning`: a scheme says which labels are versions
  (`validate(label)`), how they sort (`sort_key(label)`) and a new draft's label (`next(labels)`, None where it's
  given by hand). `INTEGER` - `1`, `2`, `3`, counting on - and `SEMVER` - `MAJOR.MINOR.PATCH[-prerelease]` by
  semantic versioning's precedence, labelled by hand - and a project's own, a `VersionScheme`. A document's is its
  model's `versioning`, `INTEGER` unless set, through `document.version_scheme()`, which a project's model overrides
  to pick one per document.
- `DocumentVersion.requires_reacceptance`, `True` unless given - whether people who agreed to an earlier version
  agree to it again.

### Changed

- A document version's `number` is its `label`, a `CharField(max_length=64)` in its document's scheme, unique per
  document - the constraint `<app>_<model>_label`. `new_draft(note="", label=None, requires_reacceptance=True)`
  labels a draft `label`, else the scheme's next, and refuses with a `ValidationError` one with no label
  (`label_required`), a label the scheme refuses (`label`) or one not after every version's, drafts' too
  (`label_not_higher`). `current_version()` is the published version the scheme sorts highest. The documents
  app's `0001_initial` migration is rewritten - a project owning the models regenerates its own.

## [0.67.0] - 2026-12-07

### Added

- Rich text variables: `RichTextField(variables=[Variable(name, *, label, value, source=None, snapshot=False)],
  snapshot_when=...)`. A document shows one as an inline `variable` node naming it; its value is a function of the
  row, `returns(x)` for a fixed one, and `source` says where it comes from where there's no row. A variable with
  `snapshot=True` freezes the first time the row is saved with `snapshot_when(row)` true, into the field's
  companion column `<field>_variables` - a migration in the project. A document naming a variable its field
  doesn't declare is refused at `full_clean()`, code `variable`, and each variable node is saved by its name alone.
- `field.freeze(row)` freezes a row's snapshot variables without saving it. A document version's `publish()` freezes
  each of its texts' variables before the version's frozen, and `new_draft()` copies its texts without their frozen
  values.
- `field.variable_values(row)`, `field.render_json(row, value=None)` - the document with each variable's value -
  `field.render_markdown(row)` and `field.render_text(row)`; `RichTextVariablesField` gives a row's variables over
  REST.
- Markdown writes a variable as its value, else `{{name}}`, and reads `{{name}}` back to a variable the field
  declares; two braces in text are escaped. `Format.variables(doc)` lists the variables a document shows.

### Changed

- A project's own `Format` implements `variables(doc)`, and its `from_markdown(text, variables=())` takes the names
  to read `{{name}}` into.

## [0.66.0] - 2026-12-07

### Added

- Each scheduled task's last run, as the worker ran it, on its row: `last_started_at`, `last_finished_at`,
  `last_outcome` (`Outcome`: `succeeded`, `failed`, `retried`, `ignored`, `rejected`) and `last_error`, written
  from Celery's `task_prerun` and `task_postrun`. A run is a scheduled task's when its message carries the header
  `RUN_HEADER` naming it - beat and `run/` send it - and an end is written only over its own start
  (`last_task_id`), so overlapping runs don't mix. The API answers each beside `last_run_at`. Migration
  `isik_scheduling.0003_last_run`.
- `ScheduledTask.send_options` - its `options` with its headers naming it.
- `AttachmentField(attachment_libraries=..., attachment_storage=, attachment_upload_to=, attachment_storages=)` -
  a protected key to an attachment, writing its row's use, refused outside its libraries or storages.
  `field.store()` uploads through either field.
- `add_to_library()`, `remove_from_library()` - refused while a use reaches the file through that library alone -
  `rename_attachment()` and `delete_attachment()`.
- `AttachmentViewSet` (`isik.django.apps.attachments.drf`) - the attachments over REST: a list filtered by library,
  type and use, uploads into libraries (where a named field puts its uploads), a detail with what shows it, rename
  and alt text under `If-Match`, joining and leaving libraries, and deleting one nothing shows.
- `attachment_use_drift()` also reports a row showing a file in none of its field's libraries, and a library
  holding files that isn't declared.

### Changed

- The task state model's `BOOKKEEPING_FIELDS` are its run fields with `last_run_at`. A project owning the model
  tracks its history with `@track_events(exclude=AbstractScheduledTaskState.BOOKKEEPING_FIELDS)`; `isik.E031`
  refuses a history recording any of them.
- Attachments live in libraries declared in code - `declare_library(key, *, label, add_permission, content_types,
  max_size, sweep_after)` in the module `ISIK['DJANGO']['ATTACHMENTS']['LIBRARIES']` names. A file sits in any
  number of them, each one's rules holding for it: its permission asked of a person adding a file or taking one
  out, its content types and size checked as a file joins, its names unique ignoring case, and a file swept only
  where every library holding it sweeps, after the longest of their delays. `AttachmentMembership` (swappable,
  `MEMBERSHIP_MODEL`) says which library holds which file, its name kept by triggers so the database holds a
  library's names unique.
- `Attachment` holds `name`, `alt`, `storage` (a `STORAGES` alias) and `path` in place of `file` and `sha256`, and
  `unused_since`, kept by its uses' trigger - a bookkeeping field. Its bytes live in the storage the field uploading
  it names, at `attachments/<id>/<name>` unless the field says otherwise.
- `RichTextField(attachment_libraries=..., attachment_storage=, attachment_upload_to=, attachment_storages=)`
  replaces `attachments=True`, refusing an image in none of its libraries or outside its storages. isik's
  `DocumentText.body` shows every library.
- `store_attachment()` takes the libraries to put a file in, its name, alt text, storage, path and the person
  storing it; the same bytes uploaded twice are two attachments. `sweep_unused_attachments()` takes no age - each
  library's `sweep_after` says it.
- `isik_attachments.0001_initial` is rewritten in place.

### Fixed

- A rich text heading of `#` alone, or ending in `#`s after one escaped at its start, is written to Markdown that
  reads back as it.

## [0.65.0] - 2026-12-06

### Added

- A scheduled task's `title` and `description` - what staff see it as - given to `scheduled_task()` and set or
  replaced by `override_scheduled_task()`, each a string or a lazy translation. The API answers both for each task,
  and `manage.py scheduled_tasks` lists the title. isik's own tasks each come with both.
- `Check.SCHEDULED_TASK_DESCRIPTIONS`, `isik.E033` - off unless a project turns it on: a declared scheduled task
  without a title or a description.
- The documents docs show a project holding documents of several kinds: a `kind` of its own, and `key` redeclared
  unique within each kind.

## [0.64.0] - 2026-12-06

### Added

- `RichTextField` (`isik.django.apps.common.db.richtext`, `isik[richtext]`) - a JSON column holding one editor
  document tagged with its format, `{"format": "tiptap", "doc": {...}}`, checked by `full_clean()` against the
  editor's schema with prosemirror-py. Its format is an object it's given: `Tiptap` and `ProseMirror` (any
  ProseMirror schema under prosemirror-markdown's names - plain ProseMirror, Milkdown, Remirror), each checking a
  document, writing it as Markdown and reading Markdown back in Python alone, giving its plain text and listing what
  it refers to - attachments, mentions. A node with no Markdown form is written by a hook the format is given, or
  refused - never dropped. `RichTextSerializerField` and `RichTextModelSerializerMixin` give a serializer the same
  checks. `ISIK['DJANGO']['RICHTEXT']` - `FORMAT`, `SCHEMA_PATH`. `isik.E032`.
- `isik.django.apps.attachments` - files a rich text's images show: `Attachment`, stored once per SHA-256
  (`store_attachment()`); `AttachmentUse`, which row's text shows which attachment - written by each save of a
  `RichTextField(attachments=True)`, removed with the row, a cascade included - with `PROTECT` keeping an attachment
  in use; `attachment_use_drift()` and `sweep_unused_attachments(older_than)`. Both models swappable,
  `ISIK['DJANGO']['ATTACHMENTS']`.
- `isik.django.apps.documents` - documents edited in the database: `Document` (a key), `DocumentVersion` (numbered,
  a draft until published) and `DocumentText` (one rich text per language). Triggers freeze a published version and
  its texts; a draft changes and is deleted freely. `new_draft()`, `publish()`, `current_version()`, `text(language)`
  with fallbacks. All three swappable, `ISIK['DJANGO']['DOCUMENTS']`.

### Changed

- The `tiptap` extra is `isik[richtext]`, and `comments(tiptap=True)` reads its schema through the formats'
  `load_schema()`.

## [0.63.0] - 2026-11-26

### Changed

- The admin is an extra of its own: `isik[django-admin]` brings django-object-actions and dalf, which `isik[django]`
  no longer does. A project using `isik.django.apps.common.admin` (`BaseAdmin`, `action`) installs
  `isik[django-admin]`; importing it without them names the extra.

### Fixed

- `manage.py public_names` and `isik check public_names` read a middleware written as a function - allauth's
  `AccountMiddleware` is one - beside the classes in `MIDDLEWARE`, rather than crashing on it.

## [0.62.1] - 2026-11-26

### Fixed

- A swapped-out model is constrained too - its choices and validator constraints, which isik's migration of it
  carries - so `makemigrations --check` is clean in a project owning `ScheduledTaskState`.
- `isik.E013` passes an AFTER trigger comparing every column but the model's bookkeeping fields, such as the history
  `track_events(exclude=["last_run_at"])` makes for an owned `ScheduledTaskState`.

## [0.62.0] - 2026-11-25

### Added

- `isik.django.scheduling` - scheduled tasks declared once, in code: `scheduled_task(name, task=..., every= or
  crontab=, staff_may=, on_restart=, source_editable=, paused=)`, `override_scheduled_task()` changing any - isik's
  own included - and `merge_beat_schedule(app)` putting every declared task with a schedule in a Celery app's beat.
  isik declares its apps' tasks: the notifications' and the features sweep with the schedules they had, the
  accounts deletion sweep and inbound work with none, for the project to give.
- `isik.django.apps.scheduling` (`isik[scheduling]`) - staff controls over them: each task's state in a row of a
  swappable, history-tracked model (`AbstractScheduledTaskState`); isik's beat scheduler
  (`isik.django.apps.scheduling.scheduler:Scheduler`) running the tasks as declarations and rows say, read again
  every `beat_max_loop_interval`, each task's last run kept on its row so a restart keeps its clock; `migrate` and
  each start reconciling the rows - a restart mode the code no longer
  lets staff choose set back, loudly, and at a start a `CODE` task's schedule and pause; `ScheduledTaskViewSet` -
  pause, resume, run now, reschedule, switch the restart mode, reset now or at the next start, each as the task's
  `staff_may` and `source_editable` allow, and a 403 `not_allowed_by_declaration` otherwise; `manage.py
  scheduled_tasks`, listing them and pruning rows nothing declares. `isik.E031`.
- `BOOKKEEPING_FIELDS` on a `DatabaseTimestampsModel` or `VersionedModel`: columns whose writes aren't a change to
  the row, moving neither `updated_at` nor `version` - and so neither the ETag nor a history leaving them out.
  `bookkeeping_fields(model)` names them.
- `isik.E030` (`Check.APPEND_ONLY_HISTORY`) - an event model of the project's, tracked by isik or a bare
  `pghistory.track()`, whose table doesn't refuse an update, a delete and a TRUNCATE of its events.
  `append_only=EditableHistory(reason=...)` says why one may be edited.
- The `isik` command (the `cli` extra): `isik exemptions`, listing a project's exemptions with or without Django,
  and `isik check public_names`.
- `isik.django.public_names` - every name isik puts where someone outside the project sees it, each a setting with
  a default - and `manage.py public_names`, saying which the project left at isik's default.
- `ISIK['DJANGO']['SYNC']['PROTOCOL_HEADER']`, the sync protocol's header, `Sync-Protocol` by default.
- `SharedSecret(header=..., secrets=...)`, an inbound verifier for a sender sending a secret as it is.
- `first` on `account_deletion_requested`, True for the request that set `deletes_at`.

### Changed

- The sync protocol's header is `Sync-Protocol`, not `Isik-Sync-Protocol` - `@isikk/core` 0.28.0 sends it. A
  project serving the sync app pairs with 0.28.0; one that doesn't is unaffected.
- `track_history()`/`track_events()` take `append_only=EditableHistory(reason=...)` alone: a bare `False` or `True`
  is a TypeError, and `PGHISTORY_APPEND_ONLY` isn't read - a history is append-only unless it says why not.
- The beat helpers are `isik.django.scheduling`'s: `features.schedule`, `notifications.schedule`, and the accounts'
  and inbound's `tasks.beat_schedule()` are gone - `merge_beat_schedule(app)` merges every app's, and
  `override_scheduled_task()` changes a schedule. A schedule a project passed the old helpers (`sweep_every=`,
  `every=`) doesn't carry over: each declared task runs at isik's declared schedule - the features sweep and
  `reap_stranded` every minute, `fan_out` every 10 seconds, the prunes hourly - until the project overrides it,
  `override_scheduled_task("isik.features.sweep", every=timedelta(hours=1))`. `declared_tasks()` says what each one
  runs at.
- `manage.py exemptions` prints through `isik.common.utils.exemption_listing`, shared with `isik exemptions`.
- Translating leaves Django's settings unloaded until something else loads them - a message before then is
  translated by stdlib gettext.

## [0.61.0] - 2026-11-22

### Added

- `manage.py makemessages` in the common app - Django's, its django domain reading `.mjml` templates too when no
  `--extension` names the files, so the strings of mail rendered through MJML reach the catalog.
- `recipient` (the user, or None for an address belonging to nobody) and `address` in every notice email the
  shipped senders render, and `recipient_of(delivery)` reading the same user, once per delivery, for a sender of a
  project's own.
- `source=` and `reference=` on the features app's `revoke()`, narrowing it to the grants from one source and under
  one reference - a store's refund ending the grant of the purchase refunded, and leaving a hand-made one standing.

### Changed

- A `ClientPrimaryKeyMixin` serializer's id is required in its response schema (with `COMPONENT_SPLIT_REQUEST` on),
  and optional in its request, so a generated client's row type has an id.

## [0.60.0] - 2026-11-20

### Added

- `isik.django.apps.inbound` (`isik[inbound]`) - webhooks a project receives. A source per sender
  (`declare_source()`), verified by its `verifier` - `IsikSignature` for isik's own signature, one isik project
  receiving another's - and written down once per source and sender's event id (`Unidentified(reason=...)` for a
  sender naming none), in the partition its `partition` reads from the request before anything is written. Answered
  at once; each event handed to its `@handles()` handler in a task, with the mark in the same transaction, tried
  again on `BACKOFF`, given up on after `MAX_ATTEMPTS` and retried by hand (`retry_event()`), taken back from a dead
  worker after `STRANDED_AFTER`, its payload dropped once handled where `payload_kept` says, and pruned past
  `RETENTION` by `tasks.work`. `isik.E028`.
- `isik.django.apps.accounts` - a person deleting their own account. `DeletableAccount` on the user model;
  `request_deletion()` ends every session (a `session_epoch` signs them, the password untouched) and has the
  account deleted after `DELETION_AFTER`; `cancel_pending_deletion()`, from the login, cancels it; the sweep
  deletes it with `DELETION_BACKEND` - `Erase` or `Anonymize` (a tombstone). The project registers its models'
  rows of a person with `erasure()` - any model's, a library's included - and isik its own; a row deleted takes its
  history, a field anonymized is anonymized in its history too. `isik.E029` holds every key to the user model to
  `CASCADE`, `SET_NULL`, or a registration.
- `null_label` on a features setting: None becomes a value of it, with what a person reads for it - "No limit". Its
  default is None; it's listed as `<type>_or_null`, with `null_label` beside the value or `{value: null, label}`
  among a choice's `choices`, and set and forced to None like any value. Without the feature, None under
  `AtMost(n)`/`AtLeast(n)` is `n` - as Postgres' `LEAST` and `GREATEST` answer, in `effective()` as in
  `effective_expression()`.
- Each model isik generates is set on the module it names, so the shell's automatic imports find it.

### Changed

- The inbox, subscription, device, endpoint and delivery viewsets answer a subclass's `serializer_class` before
  building their own - a subclass that set it, which was silently ignored, now gets its own serializer.
- `isik.W002` stays quiet for an owner whose app still has migrations to apply on the database - a fresh `migrate`
  no longer warns of the lock triggers it's about to install.
- `isik.E017` lets a setting be None only with a `null_label`, and refuses a `null_label` on a field that can't be
  None, beside a default that isn't None, or beside a choice of None.

### Fixed

- `lifted_constraint()` on a model with a key to another table: a write in the block left that key's check deferred
  to the commit, and Postgres refused to put the constraint back - "cannot ALTER TABLE ... because it has pending
  trigger events". The block's deferred checks now run as it ends, and every constraint deferred by default is
  deferred again.

## [0.59.0] - 2026-11-20

### Added

- `CHANNEL_DEFAULTS` and `CHANNEL_FORCED` - `{ChannelName: Policy}`, the deployment's say on a channel for every
  kind. A kind may leave out a channel either names, and is sent there under it. A kind naming a defaulted
  channel keeps its own policy; one naming a forced channel with another policy is refused at startup
  (`isik.E014`), naming the kind, the channel and both policies. A channel in both, one `CHANNELS` doesn't turn
  on, or a policy a kind couldn't have there is refused. A recorded kind is outside both. The kind's policies,
  its own and the deployment's, are what its row mirrors.
- `manage.py notices` shows each kind's channels the deployment set (`set_by`), and before a `migrate`, what it
  changes on each kind and channel - and how many endpoints' subscriptions a kind leaving webhook leaves inert
  (`pending` in `--format json`).
- `Kind.declared_policies` - the policies a kind names - beside `Kind.policies`, now its own and the
  deployment's, and `Kind.policy_set_by(channel)`.

### Changed

- `isik.W008` says that with `ENDPOINT_OWNER_FIELD` set, an endpoint owned by an account no audience holds - an
  application's - is sent nothing.

### Fixed

- The fan-out sends on the channels, under the policies, of a kind's mirrored `NoticeKindPolicy` row - as the
  preferences, the subscription endpoints and the database's guards already read them - rather than its
  declaration in code. A worker running new code before `migrate` sent by the new declaration while everything
  else answered by the old row: a kind moved to `never` on webhook stopped sending while endpoints could still
  subscribe to it, and the preferences list disagreed with what was sent. Now a change to a kind's channels takes
  effect at the `migrate` that mirrors it, everywhere at once.

## [0.58.0] - 2026-11-18

### Added

- `Audience.could_include(user)` - whether a person could ever be among an audience's recipients: True,
  False, or None where it can't be told, the default. `Subscribers` answers True. It answers from the user row
  alone; `Audience.annotations()` - `{name: expression}` - puts on the row what it doesn't hold, and the
  person is loaded once with every audience's annotations, so a list of kinds asks one query for it however
  many there are, and none when no audience annotates. `isik.E014` refuses two different audiences annotating
  one name.
- `could_reach(user, names)` - `{name: True, False or None}` for the kinds named, in that one query.
- `NoticeKindViewSet` publishes `in_audience` on each kind, and `SubscriptionViewSet` refuses a subscription
  to a kind whose audience answers False, a 409 with code `not_in_audience`. One written before stays, never
  read by the fan-out, and may be deleted.

### Changed

- Once an audience answers `could_include`, a subscription its kind's audience answers False for, which was
  a 201 writing a row the fan-out never read, is a 409 `not_in_audience`. A project's own tests that subscribe
  someone outside a kind's audience fail on it; each one was a preference that never did anything.

## [0.57.0] - 2026-11-17

### Added

- `refusal(message, *, code, status=None, **data)` takes a status - 409 unless given - and data, carried
  beside `detail` and `code` as given: a refusal saying which rows it refused and why, raised, its values
  never made messages. `Refused(body, *, status_code=None)` keeps its body as given.

### Changed

- **Breaking:** isik's `exception_handler` answers a validation error with each message's code beside it:
  every message is `{"message", "code"}`, wherever DRF puts one - a field's list, `non_field_errors`, a
  nested or `many=True` serializer's, a bare list - the shape of DRF's `get_full_details()`. A message DRF
  held alone is in a list now too: `ValidationError({"city": "Unknown."})` read `{"city": "Unknown."}` and
  now reads `{"city": [{"message": "Unknown.", "code": "invalid"}]}`. A field error read
  `{"email": ["Enter a valid email address."]}` and now reads
  `{"email": [{"message": "Enter a valid email address.", "code": "invalid"}]}`. `{"detail", "code"}` is as it
  was, a validation error raised as one message - `ValidationError({"detail": "..."}, code=...)` - among them. Every
  value in a validation error is a message, data carried in one included: carry data with `refusal()`. A client reading 400 bodies needs a reader for the new shape - `@isikk/core`'s reads both.
- `EndpointViewSet` refuses a new subscription to a kind not sent on webhook with the code
  `kind_not_sent_on_webhook`, told apart from `kind_inert_on_webhook`, a subscription held already and left
  inert.

## [0.56.0] - 2026-11-15

### Added

- `isik.django.apps.sync` (`pip install isik[sync]`), offline sync's server, speaking isik's sync protocol
  version 1 and passing every one of its fixtures (pinned in `tests/protocol/sync/v1`):
  - `syncs(name=None, *, scope, kind=None, memberships=None, viewset=None, indexed=None)` declares a model
    synced, scoped by a field - a key to the user model for a person's own rows - and `Memberships(model, user=,
    scope=, condition=None)` how people join a scope, a row coming to meet the condition granting it and one
    ceasing to revoking it.
  - The sync log, written by triggers in the transaction making each change - `upsert` and `delete` of a row,
    `old_scope` when one moves, `scope_granted` and `scope_revoked` for a person - and holding no row data. Its
    position is (`xid`, `seq`), served only below the watermark - the lowest transaction id still open in the
    database - so a cursor never passes a change that commits late. `AbstractSyncLogEntry` and
    `ISIK['DJANGO']['SYNC']['LOG_MODEL']` for a project owning it; `get_sync_log_model()`.
  - A synced model's version may cover relations: each covered relation's table gets a trigger logging the
    synced row whenever one of its rows changes.
  - `SyncViewSet`, which a project routes: `GET capabilities`; `GET changes`, a page of a person's changes with
    full, scope and model snapshots, collapsing, a signed cursor, 304 on `If-None-Match` and 410 past retention,
    each row read through its model's own viewset, with `remaining` on every page - at most how many row
    changes are still to come, `0` at the end - and `total` on every `snapshot_begin`, the rows it serves; and
    `POST push`, a batch of queued writes run by a
    `PushBackend` - isik's `ViewPushBackend` running each entry through its model's REST view, in a transaction
    of its own, with its own history context (`sync_entry`) - 413 over `MAX_ENTRIES` or `MAX_BYTES`, and
    `THROTTLE_SCOPE` counting entries.
  - `ClientPrimaryKeyMixin`, a create taking the id its client made, 409 `primary_key_taken` for one taken;
    `PerEntryThrottle`, a view's throttle push runs for each entry.
  - `add_sync_extensions`, a drf-spectacular postprocessing hook adding `x-sync` to each synced model's
    component schema.
  - `prune_sync_log(batch=None)`, `sync_feed_lag()`, and `ISIK['DJANGO']['SYNC']`'s `RETENTION`,
    `OFFLINE_PERIOD`, `PAGE_LIMIT`, `LAG_WARNING` and `PUSH` - every limit None, none, unless set.
  - `isik.E027` (`Check.SYNC`), refusing a sync setting or declaration that can't work.
- `ISIK['DJANGO']['IDEMPOTENCY']['RETENTION']` and `prune_claims(model=None, batch=None)`, deleting the claims
  spent longer ago.
- An endpoint's subscription to a kind not sent on webhook - `Policy.NEVER` there, or no webhook policy at all -
  is refused by the database too: the endpoint kind's `guard_variant` trigger refuses writing one, with
  `check_violation`. `EndpointViewSet`'s refusal stays as it was.
- A kind whose webhook policy moves to `never` keeps every endpoint's subscription to it, inert - sending nothing
  until the kind is sent again - and shows them: `manage.py notices` lists them by kind, `EndpointViewSet` gives
  each endpoint's as `inert_kinds` (`[{kind, label, variant}]`), and writing one again is refused with its own
  code, `kind_inert_on_webhook`.
- `endpoint_kinds_withdrawn` and `endpoint_kinds_restored` (`isik.django.apps.notifications.signals`), sent once
  the post-migrate mirror commits a kind's webhook policy moving to `never` or back - `sender` the kind policy
  model, `kind` its name, `endpoint_ids` the endpoints subscribed to it - once a move, never with none.

## [0.55.0] - 2026-11-15

### Breaking

- A notice kind's policy is per channel. `notifies()` and `declare_kind()` take no `policy=`; `channels` is
  a required `{ChannelName: Policy}` naming every channel `ISIK['DJANGO']['NOTIFICATIONS']['CHANNELS']` turns on,
  `Policy.NEVER` where the kind never goes out. A tuple of channels, and leaving `channels` out, are refused
  by `isik.E014`. To move a kind over: `policy=P` with no `channels` becomes
  `channels=dict.fromkeys(CHANNELS, P)` (the webhook's as below); `policy=P, channels=("inbox",)` becomes
  `channels={Channel.INBOX: P} | dict.fromkeys((Channel.EMAIL, Channel.WEBHOOK), Policy.NEVER)`.
- A channel is named by its `ChannelName` - a `str`, so the database, the policy row and REST keep plain
  names. isik's own are `Channel.INBOX`, `Channel.EMAIL`, `Channel.WEBHOOK` and `Channel.PUSH` (from
  `isik.django.apps.notifications.channels`), and `register_channel()` returns a project's:
  `SMS = register_channel("sms", "acme.notifications.SmsChannel")`. A kind's `channels` keys and every
  `CHANNELS` entry are `ChannelName`s - `isik.E014` refuses one written as plain text - so
  `channels={"email": Policy.MANDATORY}` becomes `channels={Channel.EMAIL: Policy.MANDATORY}`, and
  `"CHANNELS": ("inbox", "email")` becomes `"CHANNELS": (Channel.INBOX, Channel.EMAIL)`.
- A channel no person chooses on - the webhook, and a project's channel with `chosen_by_people = False` -
  takes `Policy.MANDATORY` (every endpoint asking for the kind gets it, as before) or `Policy.NEVER`;
  `DEFAULT_ON` and `DEFAULT_OFF` there are refused.
- `Kind.policy` is gone: `Kind.channels` holds the mapping, `Kind.policy_on(channel)` reads one channel's
  policy, `Kind.enabled_channels` the channels it's sent on and `Kind.chosen_channels` those a person
  chooses on.
- `NoticeKindPolicy.policy` is replaced by `channels`, a JSON `{channel: policy}` mirrored from the
  declaration after every migrate (`isik_notifications` 0002). A project owning the kind policy model
  (`AbstractNoticeKindPolicy`) runs `makemigrations` for the field.
- `Subscription` gains a nullable `channel` - none for every channel the kind leaves to the person - its
  unique constraint covers (user, kind, variant, channel), and `guard_variant` refuses a row covering another
  of the same person's for the kind, or part of it, and a row naming a channel the kind leaves no choice on
  (`isik_notifications_audience` 0003). A project owning the subscription model runs `makemigrations` for
  the field, the constraint and the trigger.
- `pipeline.chosen_users(notice, kind)` answers `{channel: users}`.
- `KindIsMandatory` is raised for a kind leaving no choice on any channel; a channel leaving none raises the
  new `ChannelNotChosen` (code `channel_not_chosen`). A subscription covering part of the one asked for is
  refused, as one covering all of it was.
- REST: a kind in `NoticeKindViewSet` is `{kind, label, description, variants, channels}`, `channels` being
  `{channel: {policy, may_change, enabled, enabled_variants, forced, forced_enabled, forced_variants,
  forced_reason}}` for every channel the kind is declared on, `never` ones too. A subscription carries
  `channel`. `kind_states()` answers the same per channel.
- `SUBSCRIPTION_FORCED_KIND`'s notice snapshot carries `channel`.
- `HistoryContextMiddleware`'s `"request_id"` context key is the request's own id, a uuid7 made for every
  request and never read from it. The id a proxy or a calling server sends in `REQUEST_ID_HEADER` is
  `"correlation_id"` - name it in `CONTEXT_KEYS` to keep it, and read `metadata["correlation_id"]` where
  `metadata["request_id"]` was the sent id. A sent id is kept only once `REQUEST_ID_VALID` takes it - a
  UUID, unless set - and replaced by the request's own otherwise.
- `HistoryContextMiddleware` answers every response with the correlation id under `REQUEST_ID_HEADER`. A
  deployment whose edge adds that header sets `ISIK['DJANGO']['HISTORY']['RETURN_REQUEST_ID']` to False:
  nginx's `add_header` appends, so both answering sends it twice.

### Added

- `Policy.NEVER`, `ChannelName`, and `Channel.INBOX`, `Channel.EMAIL`, `Channel.WEBHOOK` and `Channel.PUSH`.
- `subscribe()`, `unsubscribe()`, `force_subscription()` and `release_subscription()` take `channel=`, and
  `SubscriptionViewSet` takes `channel`.
- `Channel.chosen_by_people`, False on the webhook channel.
- `request.request_id` and `request.correlation_id` on every request `HistoryContextMiddleware` serves,
  whatever its method; `"correlation_id"` and `"trace_id"` (the request's Sentry trace, off its
  `sentry-trace` header) as `CONTEXT_KEYS`; `ISIK['DJANGO']['HISTORY']['REQUEST_ID_VALID']`, what a sent id may
  be (a callable or a dotted path to one, `is_uuid` unless set), and `RETURN_REQUEST_ID`.
- `HistoryContextMiddleware.identify(request)`, giving a request its ids unless it has them; `get_context()`
  calls it, so it answers for a request that hasn't been through the middleware, such as one a test builds.
- `ISIK['DJANGO']['HISTORY']['REQUEST_ID_REFUSED']`, what a sent id `REQUEST_ID_VALID` refuses does - a callable
  `(request, header, value)` or a dotted path to one, answering a response to answer the request with instead of
  serving it, or None to serve it under its own id. `log_refused_request_id`, logging the header and the value at
  WARNING, unless set; `refuse_request_with_400` answers 400 `{detail, code: "request_id_refused"}`.
- `AddContextColumn(name, column_type, key=None, index=True)`, a migration operation adding a real, typed
  (`"uuid"` or `"text"`), indexed column to pghistory's context table, generated by Postgres from a key of
  each row's metadata - and `context_rows(**{name: value})`, the context rows holding a value, to filter
  events by.
- `EndpointViewSet` refuses a kind whose webhook policy is `Policy.NEVER`, naming it.
- `isik.E014` refuses a channel named by plain text - a kind's `channels` key or a `CHANNELS` entry - a
  configured channel a kind leaves unnamed, a channel it names that `CHANNELS` leaves off, `channels` that
  aren't a mapping or name something other than a `Policy`, and a choice on a channel no person chooses on.

## [0.54.0] - 2026-11-14

### Added

- `ISIK['DJANGO']['FEATURES']['HOLDS_EVERY_FEATURE']`: the holders holding every declared feature with no grant -
  the platform's own row, a customer of nobody. A `Q` over the holder model, or the name of a boolean field of it.
  `has_feature()`, `held_features()`, `features_at()` and `effective()` answer so, and so do `effective_expression()`
  and the new `has_feature_expression(feature)` - `has_feature()` as SQL, to filter holders by. A grant or revoke
  to such a holder tells nothing. `isik.E017` refuses a value that's neither. A `Q` of exact lookups on the
  holder's loaded columns is read off the holder, with no query; any other is asked of its row once.

### Fixed

- A choice field reading a model field with retired values (`with_choice_rules`) described its response as the
  field's choices alone, so a generated client's type had no room for the retired value a row still holds. Under
  isik's `AutoSchema` the response is `oneOf` the field's enum and the retired values, listed again as
  `x-retired`; a request is the enum alone, with `COMPONENT_SPLIT_REQUEST`.

## [0.53.0] - 2026-11-13

### Breaking

- `ScopedForeignKey` honors `to_fields` and `from_fields`, which it took before only to set aside: a key given
  them references the columns they name. A string, an empty tuple, `from_fields` without `to_fields` or of
  another length, `from_fields` not starting with `<name>_id`, or either naming the scope is a `TypeError`.

### Added

- `EnumField` and `with_choice_rules` (`isik.django.apps.common.db`): a field's choices held to how they change.
  `retired` values are out of the field's choices and kept by a row already holding one; nothing writes one anew.
  `transitions` are the moves an update makes from one value to another, null among them on a nullable field. Both
  hold in `full_clean()` (`retired_choice`, `invalid_transition`) and at the column, through the field's CHECK,
  which admits the retired values, and a `<field>_choice_rules` trigger. `EnumField(enum, ...)` is a `TextChoices`
  enum's `CharField`, as long as its longest value, or an `IntegerChoices` enum's `IntegerField`, its migration the
  plain field's. `with_choice_rules(field, ...)` gives any field with choices its rules.
- `ScopedForeignKey(..., to_fields=("id", "kind"))` references any unique column set of its target after the
  scope - `(scope, <name>_id, kind)` to `(scope, id, kind)`, so a row's copy of its target's `kind` can't drift
  from it. `from_fields` names the key's own fields for them, the same names unless given. Its constraint and
  index take every column; assigning the key sets each. isik never declares the target's unique constraint:
  `isik.E025` refuses a key whose columns no unique constraint of the target holds - naming the
  `UniqueConstraint` to add - a field it names that isn't there, and a first `to_fields` that isn't a UUID.
- `Check.CHOICE_RULES` (`isik.E026`): choice rules on a model other than a managed, concrete
  `FullCleanOnSaveModel`.

## [0.52.0] - 2026-11-12

### Added

- `ScopedModel` and `ScopedForeignKey` (`isik.django.apps.common.db`): rows the database keeps in one scope - a
  campaign, a workspace. A `ScopedModel` names its `scope_field` and is unique on `(scope, id)`. A
  `ScopedForeignKey` to another model scoped by the same field is one foreign key over `(scope, <name>_id)`,
  referencing the target's `(scope, id)`, deferrable where `deferrable` says - with its `<name>_id` column, an
  index on `(scope, <name>_id)`, and the ORM's relation: traversal, `select_related`, reverse accessors, and the
  scope set from the target on assignment. `ScopedForeignKeyConstraint` is the foreign key itself, added once
  every table of its migration exists, and validated by `full_clean()`. `refresh_from_db()` reads a key's target
  again with its columns, on Django 5.2 too.
- `ScopedRelatedField` (`isik.django.drf.serializers`): a `ScopedForeignKey` in a serializer, read from its
  column and written as an id looked up in the request's scope.
- `Check.SCOPED_KEYS` (`isik.E025`): a plain key between two models scoped by the same field, a scoped key to a
  model scoped by another or keyed by something other than a UUID, and a scoped model naming no scope field.

### Fixed

- An unmanaged model on `BaseModel` - a view, a foreign table, a legacy table mapped read-only - registers none
  of isik's row triggers (`protect_created_at`, `stamp_updated_at`, `bump_version`). Its storage is something
  else's, and on a view Postgres refused the BEFORE UPDATE trigger at `pgtrigger install`.
- The columns the features app makes on a project's overrides model are named - `<name>_forced`, `_forced_value`,
  `_forced_source` and `_forced_reason` from the setting's `label`, else its name in words, and the setting's own
  column from its field's `verbose_name`, else the label - so `isik.E019`'s `Name.VERBOSE_NAME` holds them, and the
  project needn't. `makemigrations` writes an `AlterField` for each, with no SQL.
- `concurrency_relations` naming a many-to-many through a model the project declares - the through model
  `Check.DECLARED_NAMES`' `Name.THROUGH_MODEL` asks for - failed every command as the models loaded: the lock was
  registered before the through model's key to its owner had resolved its target, so Django found no key to the
  owner. isik finds that key by the target it names, and reads the column it references off the owner.
- `isik.E018` measures the columns a model has - a field with no column of its own, a `ForeignObject`, raised a
  `TypeError` there.

## [0.51.0] - 2026-11-12

### Added

- `Check.DECLARED_NAMES` (`isik.E019`) holds a project's models to every name it declares, each kind a `Name`
  member in `CheckOption.NAMES` - every one by default: `TABLE` and `INDEX`, as before, and `RELATED_NAME`,
  `RELATED_QUERY_NAME`, `THROUGH_TABLE` (a many-to-many's join table), `THROUGH_MODEL` (a many-to-many going
  through a model of the project's) and `VERBOSE_NAME` (a model's `verbose_name` and `verbose_name_plural`, and
  each field's). It takes `CheckOption.INHERITED_FROM_LIBRARIES` too, like `Check.DOCUMENTATION`. Every name but
  a table's and an index's is held of the models a project writes - Django's, isik's and pghistory's generated
  models are their generators' to name. It stays off until a project turns it on.
- Every field of isik's abstract bases and models declares its `verbose_name`, every relation its
  `related_query_name`, and every model its `verbose_name_plural` - each the name Django gave it, so a project's
  models on them are held only to their own names. `IdempotencyClaimWithBody`'s plural reads "idempotency claims
  with body".

### Breaking

- `declared_name_problems()` moved to `isik.django.apps.common.db.names`, and takes `names` and
  `inherited_from_libraries`.
- A project with `Check.DECLARED_NAMES` on is held to the new names too, unless its `CheckOption.NAMES` lists
  `{Name.TABLE, Name.INDEX}` alone.
- isik's migrations name each field's `verbose_name` and relation's `related_query_name`, so `makemigrations`
  writes an `AlterField` for each field a project's models inherit from isik's bases. Neither changes the
  database.

## [0.50.0] - 2026-11-08

### Added

- `ISIK`, the one Django setting every part of isik is configured in (`isik.django.conf`), keyed by isik's own
  layers: `EXEMPTIONS`, read by isik's non-Django code too, and `DJANGO` - `CHECKS`, `PRIMARY_KEY`,
  `SCHEMA_LANGUAGE`, `FEATURES`, `NOTIFICATIONS`, `SMS`, `HISTORY`, `SESSIONS`, `IDEMPOTENCY`, `DRF`, `FEEDBACK`,
  `TEMPLATED_FIELDS`. A swappable model is named in its area like everything
  else (`ISIK["DJANGO"]["FEATURES"]["GRANT_MODEL"]`), and isik gives Django the top-level setting it swaps the model
  by (`ISIK_FEATURES_GRANT_MODEL`) when its apps load. `isik.E022` refuses a key isik doesn't read, naming the one
  it's closest to; `isik.E023` a top-level swappable setting a project set itself that names another model than
  `ISIK` does.
- `override_isik(**changes)`: `override_settings` for `ISIK`, an area's keys given replacing the project's and
  every other key kept - a decorator or a context manager, over `ISIK` as it is when entered. `isik_with()` is the
  dict it sets; `isik_areas(settings)` reads, sets or deletes one area whole on pytest-django's `settings`.
- `isik.django.sms` (`sms` extra): text messages sent through senders configured in `ISIK["DJANGO"]["SMS"]`,
  `{alias: {"BACKEND", "OPTIONS"}}` - the shape of Django's `CACHES` and `STORAGES`, and of `MAILERS` from 6.1. `send_sms(to, body, using=...)` and
  `SMSMessage(...).send()` answer a `SendStatus` - a `RecipientStatus` per number, each sent as a message of its
  own - with `media_urls`, `metadata`, `send_at`, `validity`, `status_callback`, `message_type` and
  `provider_extra`. Senders: console (one line a message), locmem (`isik.django.sms.outbox`, with `respond()` to
  script a number's answer), dummy, file (JSON lines), Twilio (its REST API over httpx, no SDK: auth token or API
  key, Messaging Services, regions, refusals mapped to `invalid`/`rejected`, `SMSRateLimited`, and only a request
  that never reached Twilio tried again) and failover (the next sender only when one couldn't be reached). Every
  sender takes `fail_silently`, `from_`, `status_callback`, `ignore_unsupported_features` and
  `ignore_recipient_status`; a project's own subclasses `BaseSMSBackend` and sends one message to one number.
  `pre_send` (which may cancel), `post_send`, `delivery` and `inbound` signals; Twilio's status and inbound
  webhook views, checking `X-Twilio-Signature` with the auth token or a rotated one, and flagging an opt-out;
  `supersedes()` for reports arriving out of order; `segments()` for GSM-7/UCS-2 parts. isik's pytest plugin
  makes every configured sender the locmem one for a test run and empties the outbox before each test.
  `isik.E024` refuses a sender configured wrong; `isik.W010` warns of one sending nothing anywhere with DEBUG off.

### Breaking

- Every isik setting moved into `ISIK` - nothing reads the old names:

  | was | is |
  |---|---|
  | `ISIK_EXEMPTIONS` | `ISIK["EXEMPTIONS"]` |
  | `ISIK_CHECKS` | `ISIK["DJANGO"]["CHECKS"]` |
  | `ISIK_PRIMARY_KEY` | `ISIK["DJANGO"]["PRIMARY_KEY"]` |
  | `ISIK_SCHEMA_LANGUAGE` | `ISIK["DJANGO"]["SCHEMA_LANGUAGE"]` |
  | `ISIK_FEATURES` | `ISIK["DJANGO"]["FEATURES"]` |
  | `ISIK_NOTIFICATIONS` | `ISIK["DJANGO"]["NOTIFICATIONS"]` |
  | `ISIK_FEATURES_<X>_MODEL` | `ISIK["DJANGO"]["FEATURES"]["<X>_MODEL"]` |
  | `ISIK_NOTIFICATIONS_<X>_MODEL` | `ISIK["DJANGO"]["NOTIFICATIONS"]["<X>_MODEL"]` |
  | `HISTORY_CONTEXT_KEYS`, `_VERSION`, `_BUILD` | `ISIK["DJANGO"]["HISTORY"]["CONTEXT_KEYS"]`, `["CONTEXT_VERSION"]`, `["CONTEXT_BUILD"]` |
  | `HISTORY_REQUEST_ID_HEADER` | `ISIK["DJANGO"]["HISTORY"]["REQUEST_ID_HEADER"]` |
  | `HISTORY_TASK_DISPATCH_ON_COMMIT` | `ISIK["DJANGO"]["HISTORY"]["TASK_DISPATCH_ON_COMMIT"]` |
  | `SESSION_HEADER_NAME` | `ISIK["DJANGO"]["SESSIONS"]["HEADER_NAME"]` |
  | `DEAD_SESSION_HEADER` | `ISIK["DJANGO"]["SESSIONS"]["DEAD_SESSION_HEADER"]` |
  | `IDEMPOTENCY_CLAIM_MODEL`, `_BODY_CODEC`, `_LOCK_TIMEOUT`, `_NORMALIZE` | `ISIK["DJANGO"]["IDEMPOTENCY"]["CLAIM_MODEL"]`, `["BODY_CODEC"]`, `["LOCK_TIMEOUT"]`, `["NORMALIZE"]` |
  | `DRF_PAGINATION_MAX_PAGE_SIZE` | `ISIK["DJANGO"]["DRF"]["PAGINATION_MAX_PAGE_SIZE"]` |
  | `FEEDBACK_COMMENTS_TIPTAP_SCHEMA_PATH` | `ISIK["DJANGO"]["FEEDBACK"]["COMMENTS_TIPTAP_SCHEMA_PATH"]` |
  | `TEMPLATE_FIELDS_DELIMITERS`, `_UNDEFINED`, `_POLICY` | `ISIK["DJANGO"]["TEMPLATED_FIELDS"]["DELIMITERS"]`, `["UNDEFINED"]`, `["POLICY"]` |

  Only the names move: every default stays what it was - `IDEMPOTENCY.LOCK_TIMEOUT` unset is still 10 seconds,
  `HISTORY.CONTEXT_KEYS` unset still adds no key to the history context - and nothing reads a setting at another
  time than before.

  The top-level swappable settings still exist - isik sets them from `ISIK`, and migrations keep naming
  `settings.ISIK_NOTIFICATIONS_NOTICE_MODEL` - so a project's migrations don't change for them. A test overriding
  an old setting overrides nothing now: `settings.ISIK_NOTIFICATIONS = {...}` becomes
  `isik_areas(settings).NOTIFICATIONS = {...}`, and `override_settings(ISIK_CHECKS=...)` becomes
  `override_isik(DJANGO={"CHECKS": ...})`.
- Every message and `db_comment` naming a setting names its place in `ISIK` - `ISIK['DJANGO']['NOTIFICATIONS']['MAX_ATTEMPTS']`
  for `ISIK_NOTIFICATIONS' MAX_ATTEMPTS`. Every `id` isik keys says `ISIK['DJANGO']['PRIMARY_KEY']'s` in its
  `db_comment`, so `makemigrations` writes an `AlterField` for each model of the project's keyed by
  `UUIDPrimaryKeyModel`, and for `SweepCursor.next_sweep_at` where it's the project's. Django writes a changed
  `db_comment` on Postgres as an `ALTER COLUMN ... TYPE` to the same type, then a `COMMENT ON`, and Postgres refuses
  the first on a column a trigger's definition uses - so a project with such triggers on `id` can't stack the
  `AlterField`, and regenerates the app's migrations to take the new comment into its `CreateModel`. The error is
  Postgres's about the trigger, not one naming a comment.

## [0.49.0] - 2026-11-06

### Added

- `redeclare(field, **changes)` (`isik.django.apps.common.db`): the field an abstract model declares - read off
  it, `AbstractUser.first_name`, or given itself - built again from its own `deconstruct()` with `changes` made,
  to declare on a model inheriting it. The library's `max_length`, `unique`, `default`, choices and validators are
  kept, not copied by hand, so they can't drift. Any constructor argument can be changed; an argument the field
  doesn't take fails at import. A field declared further up - `AbstractUser`'s `password` from `AbstractBaseUser`,
  `is_superuser` from `PermissionsMixin` - is reached the same way. A concrete model's field, and a call changing
  nothing, are refused.
- `if_unset(value)`: a `redeclare()` argument used only where the library left it at Django's default - Django's
  own `help_text` on `is_staff` stays, the `db_comment` it never wrote is filled.
- isik's own models pass `isik.E010` with every field checked, libraries' included; a test holds them to it.

### Breaking

- **`isik.E010` has no way out per field.** An `Exemption` given as a field's `help_text` or `db_comment` no
  longer answers for it - whatever it shows as. Which fields are checked is decided once, in `ISIK_CHECKS`:
  every field (the default), the project's own (`CheckOption.INHERITED_FROM_LIBRARIES: False`), or none
  (`CheckOption.ENABLED: False`). A field a library's abstract base declares is described with `redeclare()`.
  A project's own exemption types still exist, and `manage.py exemptions` still lists them; they just don't
  satisfy this check.
- **`CheckOption.EXEMPTION_TYPES` is removed.** Setting it is `isik.E012`. (It also never could say "none":
  an empty list fell back to every `Exemption`.)
- `documentation_problems(app_configs, inherited_from_libraries=True)` takes no `exemption_types`.
- `isik.E010`'s message ends "say what it holds." - no longer "or give an exemption why not." - and its hint
  points at `redeclare()` and `ISIK_CHECKS`.
- **Every exemption rule of isik's is prefixed by its layer**: `isik.django.` for the Django layer, `isik.` for
  the rest - rules share one namespace with every project's, and an unprefixed one could take a slug a project
  had every reason to think was free. Renamed:
  - `isik.<rule>` -> `isik.django.<rule>` for `idempotency.key`, `idempotency.replay`, `precondition`,
    `precondition.readable-version`, `request-policy`, `serializer-registry`, `viewset-registry`,
    `guarded-fields.writes-none`, `guarded-fields.unguarded`, `not-atomic`, `validators.database-form`,
    `concurrency-token.unproven`, `concurrency-parts.unproven`, and the five `notifications.*`.
  - `constraints.violation-message` -> `isik.django.constraints.violation-message`.
  - `settings.option`, `settings.environment-variable`, `settings.question`, `settings.question.asked-at-use`,
    `settings.question.replaced-by-flow`, `settings.constant` -> `isik.settings.*`.
  - A request policy's exemptions list under `isik.django.policy.<name>`, not `policy.<name>`.

  A project's `ISIK_EXEMPTIONS` keys, `exemption_requirements()` calls and `manage.py exemptions --rule`
  arguments naming one take the new name - and so does anything else that names one, a test asserting a rule is
  registered included: search for the old slugs, not only for exemptions declared. Everything under `isik.` is
  isik's; a project's own rules keep its own prefix, or none.
- The `Exemption` docs' examples are a project's own `api-docs.summary` rule, not `schema-docs.help-text`, and
  a malformed rule's error gives `'api-docs.summary'` as its example slug.

## [0.48.1] - 2026-11-06

### Fixed

- **A `FlattenedSingletonRelatedMixin` field over a `unique=True` column was a 500 on every non-empty write**
  (`'CharField' object has no attribute 'source_attrs'`): its inner field was never bound, and DRF's
  `UniqueValidator` reads that. Bound, it would still have checked the wrong row - DRF leaves out the
  serializer's own instance, the parent, not the singleton row - so it is now unique among every row but the one
  the parent holds: the unchanged value passes, a value any other row holds is a 400 naming the field (`unique`),
  in one query. A concurrent update taking the value before the save is the same 400 as a concurrent create,
  not a 500.
- **`FlattenedOneToOneMixin` refused a `unique=True` value the related row already held**: DRF's
  `UniqueValidator` left out the parent's pk, not the related row's. It leaves out the related row now.

## [0.48.0] - 2026-11-02

### Added

- Every constraint isik generates says what it refuses, with a `violation_error_code`: `*_choices` names the
  field and its values (`invalid_choice`), `*_validators` names the field (the validator's code, or
  `invalid`), and the features overrides' and forceable subscriptions' `*_forced_exactly` and
  `*_chosen_or_forced` say what a force needs. Before, each answered with its name:
  `Constraint "users_user_language_choices" is violated.`
- `isik.E021` (`Check.CONSTRAINT_MESSAGES`): a constraint of the project's models answering a violation with
  Django's default. A `UniqueConstraint` over plain fields with no condition answers already - Django words it.
- `NoViolationMessage(reason=...)`, the exemption from it, given where the message would be. A violation still
  names the constraint in Django's default wording, translated; `manage.py exemptions` lists it.
- `drf_validation_error(e)`: the DRF `ValidationError` a Django one is, codes kept.

### Breaking

- **`exception_handler` answers Django's `ValidationError` with a 400, not a 500.** It was only half true that
  constraints gave 400s: DRF builds its own validator from a `UniqueConstraint`, so those never reached the
  database, but it never calls `full_clean()` - a `CheckConstraint` refused the row in
  `FullCleanOnSaveModel.save()`, after the serializer passed, and escaped the view as a 500 unless the view
  carried `django_to_drf_validation_error`. Now its message is what the client reads.
- **A test matching a constraint's name** - `pytest.raises(ValidationError, match="<constraint name>")` - fails
  once the constraint has a message: the error says the message now, not the name. Match what a caller is shown.
- The new messages are translatable. `makemessages` may mark them fuzzy against older, different strings;
  check for fuzzy entries before compiling a catalog.
- **`isik.E021` is an error from this version.** `manage.py check` fails on each constraint of the project's
  models with Django's default message until it has one of its own or a `NoViolationMessage`.
- **Migrations:** every model with a generated `*_choices`, `*_validators` or `*_forced_exactly` constraint - an
  owned model on an isik base, a `FullCleanOnSaveModel` with choices or validators - wants an `AlterConstraint`
  for its message: metadata only, nothing changes in the database. isik's own apps need none.
- `django_to_drf_validation_error` keeps each message's code, and a model's own error - a constraint's, keyed
  `__all__` by Django - is under DRF's `NON_FIELD_ERRORS_KEY` (`non_field_errors`), not `__all__`.

## [0.47.0] - 2026-11-02

### Breaking

- **Every isik app's migrations are generated again from scratch** - `0001_initial`, and `0002_initial` where an
  app's keys need another app's models first - with no upgrade path. Before 1.0 isik ships its schema as it is,
  not the steps that led to it. Nothing about the schema or the code changed.
- A database migrated by 0.46.0 needs nothing: the initials keep the names it recorded, and the schema is
  0.46.0's. It keeps three `django_migrations` rows naming migrations that are gone -
  `isik_features.0003_sweep_cursor_next_sweep_at`, `isik_features.0004_status_and_history`,
  `isik_notifications.0002_status_and_history` - which Django ignores; leave them. One on an earlier isik runs
  0.46.0's migrations first.

## [0.46.0] - 2026-11-02

### Added

- `revoked_after(at)`: the revoke in a grant's history after a moment or an expression - what the boundary
  sweep and `features_at(holder, when)` read for any moment but now.
- `history_swapped_with(tracked, setting)`: keys a shipped model's history to what its swappable setting names,
  where the history is swapped out with the model.
- isik's own `FeatureGrant` and `NoticeKindPolicy` are tracked (`FeatureGrantEvent`, `NoticeKindPolicyEvent`),
  each history swapped out with its model.

### Fixed

- A grant revoked "later" can't exist: a revoke was a time any write could set ahead, which `live_grants()` read
  as still in force and the features view and `revoke()` read as revoked already.

### Breaking

- **`AbstractFeatureGrant.revoked_at` is `status`** (`GrantStatus`: `active`, `revoked`). Every read about now
  tests the column; when a grant was revoked is in its history alone, the transaction's time that revoked it.
  A trigger refuses a revoke undone, and a grant written revoked. `isik_features.0004` turns a grant revoked
  before into `revoked`, with no revoke in its history - so it reads as revoked before every boundary.
- **A grant model has to be tracked**: `isik.E017` refuses one with no history, one whose history can be edited
  or leaves `status` out, and one whose update events don't record a change of it. isik's own is; one of a
  project's own takes `@track_events()`.
- **`AbstractNoticeKindPolicy.retired_at` is `status`** (`KindStatus`: `active`, `retired`) - once, never
  undone, and no kind written retired. `isik_notifications.0002` carries a retired kind over. The notice
  trigger, `raise_notice()`, the API, the checks and `manage.py notices` read the status.
- A project owning its grant or kind policy model gets `status` in place of the stamp in its next migration.

## [0.45.0] - 2026-11-01

### Added

- `ISIK_FEATURES["SWEEP"] = "next_boundary"`: the boundary sweep runs when a boundary is due rather than
  every so often. Each `grant()` with a start or an end to come, once committed, and each sweep schedule
  one run at the next boundary (`schedule_next_sweep()`), no further off than `SWEEP_LOOKAHEAD` (an hour
  unless set); the beat stays as the backstop. `"interval"`, the default, is the sweep as it was. A check
  refuses a `SWEEP` it doesn't know, and `"next_boundary"` without Celery.
- `AbstractSweepCursor.next_sweep_at`, the run `"next_boundary"` has pending (migration
  `isik_features.0003`).
- isik's four change conditions (`AnyChange`, `AnyDontChange`, `AllChange`, `AllDontChange`) print as
  they were written - `AnyChange('name', exclude=['notes'])` - wherever one is printed.
- `match_mode_filters(name, field_name=..., mode_param=None)`: a `MatchModeFilter` and its mode, declared
  as a `MatchModeChoiceFilter` - so the mode is checked against `MATCH_MODES` and a schema, and every client
  generated from one, publishes it. `mode_param` is `<name>_match` unless given.
- `none_during_schema_generation(answer=...)`: what a guarded method answers with while a schema is
  generated - a value, or `f(view)` - for a method returning something other than the viewset's own rows.
  Bare, it's `self.model.objects.none()` as before.
- `APPEND_ONLY_TRIGGERS`, the names of the triggers keeping a tracked model's event table append-only.
- `track_history(*trackers, context_fields=(), append_only=None, **kwargs)`: `pghistory.track()` as called,
  with isik's context fields, the refusal of one named like a tracked field, and append-only event tables -
  for a model `track_events()`'s defaults don't fit (a proxy over another app's model, trackers of its own).
  `track_events()` is now `track_history()` with its defaults.
- `ModelMatchModeFilter`, and `match_mode_filters(..., queryset=...)` making one: `MatchModeFilter` over
  rows - a `ModelMultipleChoiceFilter`, each value repeating the parameter, one naming no row a 400.

### Fixed

- `manage.py notices` shows each kind's condition as the SQL its trigger tests, not an object's address.
- A `FlattenedSingletonRelatedMixin` field is described in a schema as the field it writes through - its type
  and limits, and nullable - where drf-spectacular warned it couldn't resolve it and defaulted to a string.
  Its class is public, `FlattenedSingletonField` (was `_SingletonField`).

### Breaking

- **`HistoryContextTask` sends its message once the dispatching transaction commits, by default.** A
  worker no longer reads a row its request hasn't committed, or rolled back. `dispatch_on_commit = False`
  on a task, or `HISTORY_TASK_DISPATCH_ON_COMMIT = False` for every task that doesn't say, sends at once
  as before.
- **`track_events()` makes the event table append-only, by default**: pghistory's `append_only` trigger
  refusing updates and deletes, and `ProtectTruncate` as `protect_truncate` refusing a `TRUNCATE` (both
  names in `APPEND_ONLY_TRIGGERS`, from `isik.django.apps.common.db`). Every
  tracked model's event table gets the two in its next migration. `track_events(append_only=False)` leaves
  a model's out, and pghistory's own `PGHISTORY_APPEND_ONLY = False` every one that doesn't say. A project
  that added its own protection to its event tables has both until it drops one: drop its own, or pass
  `append_only=False`. The refusal is pghistory's one trigger for both operations, so its message reads
  "Cannot update or delete rows from <table> table" - a test or handler matching a message of its own
  per operation needs changing.
- **The pytest plugin's entry point is `isik`** (was `isik_notifications`), and it lets a
  `transaction=True` test's flush through wherever a table refuses a `TRUNCATE` - not only where the
  notifications ledger is installed. A project disabling it by name (`-p no:isik_notifications`) uses
  `-p no:isik`.
- A project owning its sweep cursor (`ISIK_FEATURES_SWEEP_MODEL`) gets `next_sweep_at` in its next
  migration.

## [0.44.0] - 2026-10-30

### Added

- `DatabaseUUID7()`: a uuid7 the database makes, for a key a row written in SQL gets - a trigger's - as a
  `db_default`. The 12 bits after the version are the fraction of its millisecond, as PostgreSQL 18's
  `uuidv7()` has them, so keys made later sort later. It's one expression and needs nothing installed
  (PostgreSQL 13 and later).
- `new_primary_key`, `uuid7` and `DatabaseUUID7` are exported from `isik.django.apps.common.db`.
- The history schema types a filter whose form field is a `UUIDField` as `format: uuid`, the actor filter
  among them when the user model is keyed by a UUID.
- [docs/primary-keys.md](docs/primary-keys.md): every key isik has is a UUID called `id` from
  `new_primary_key()`, and `tests/test_primary_keys.py` holds it.

### Fixed

- Each isik migration waits for the swappable models its keys name, so a project's app holding a
  swapped-in model migrates first. Before, a trigger's operation could render a state naming a model that
  wasn't there yet, depending on the order the plan happened to take.
- A holder that isn't saved yet holds no features and has no overrides row whatever its key - judged by
  `_state.adding`, not by a missing key, which a UUID default never leaves missing.

### Breaking

- **Every primary key is a uuid7 called `id`.** `ISIK_PRIMARY_KEY` replaces `ISIK_PRIMARY_KEY_DEFAULT` and
  defaults to isik's `uuid7` - set `ISIK_PRIMARY_KEY = "uuid.uuid4"` for the old random keys. It now keys
  everything:
  - the notices, policies, subscriptions, inbox items, endpoints, endpoint kinds, devices, idempotency claims
    and sweep cursor, which were sequences;
  - every model a maker generates (`votes()`, `bookmarks()`, `notes()`, `comments()`, `tags()`) whose base
    declares no key, where it was the app's `DEFAULT_AUTO_FIELD`;
  - every abstract base a project subclasses (`AbstractTag`, `AbstractOverrides`, the audience bases, the
    channel deliveries).
- `uuid7()` counts up within a millisecond (RFC 9562's method 1): 48 bits of milliseconds, a 42-bit
  counter started at random each millisecond, then 32 random bits. In one process each key sorts after the
  one before.
- `Feature` and `NoticeKindPolicy` are keyed by `id`, their names unique: `Feature.name`, and
  `NoticeKindPolicy.name` - its `kind` column is renamed. Every key to them stores the uuid, so
  `notice.kind_id`, `subscription.kind_id` and `grant.feature_id` are uuids. Look a row up by name with a join
  (`kind__name="..."`, `feature__name="..."`). `notice.kind.name` is the name - isik's own queries load it
  with `select_related`. A trigger's snapshot of a grant's `feature` carries its uuid. The uuid is made
  by each database's mirror, so it names nothing in another: an export, an archive, a queued message or a
  warehouse carries the name, and resolves it again where it lands.
- Grants prefetched with their holder are answered from only when each grant's feature was loaded with it -
  `Prefetch("feature_grants", queryset=get_grant_model().objects.select_related("feature"))`. Without the
  features, they're read again, one query per holder.
- `subscribe()` and `force_subscription()` refuse a kind with no policy row (`ValueError`), and take a
  policy row as it is.
- A delivery's channel row (webhook, email, inbox, push) has an `id` of its own beside its one-to-one key
  to the delivery, which was its primary key.
- The `__str__` of a notice, subscription, inbox item and endpoint kind starts with the kind's id rather
  than its name, so it reads no row.
- **Every isik migration starts again**, with no upgrade: `0002_isik_names` and `RenamedTables` are gone.
  A database migrated by an earlier isik drops isik's tables and their `django_migrations` rows before it
  migrates - the new `0001_initial` has the old one's name, so Django would take it as applied.

## [0.43.0] - 2026-10-30

### Added

- `Check.META_INHERITANCE` (`isik.E020`): a model of the project's apps whose own `Meta` drops options an
  abstract base's `Meta` declares - ordering, constraints, indexes, triggers, `get_latest_by` - because it
  doesn't inherit it. Django takes a model's `Meta` whole and says nothing.
- `Check.DECLARED_NAMES` (`isik.E019`), off unless `ISIK_CHECKS` turns it on: a model of the project's apps
  with no `Meta.db_table`, or a `Meta.indexes` entry Django named - for a project naming every table and
  index itself. `OFF_UNLESS_ASKED` lists the checks a project turns on rather than off.
- `fitted_name(table, rule, limit=...)`: `limit=` fits an index's name inside Django's 30 characters.

### Breaking

- isik's own tables are named `isik_` and the model's name, the words spaced, the app label not repeated:
  `isik_feature`, `isik_feature_grant`, `isik_sweep_cursor`, `isik_notice_kind_policy`, `isik_notice`,
  `isik_fan_out_shard`, `isik_delivery`, `isik_webhook_delivery`, `isik_email_delivery`,
  `isik_inbox_delivery`, `isik_push_delivery`, `isik_delivery_attempt`, `isik_subscription`,
  `isik_inbox_item`, `isik_endpoint`, `isik_endpoint_kind`, `isik_device`, `isik_idempotency_claim`,
  `isik_idempotency_claim_with_body`. Constraints and indexes are named after their table:
  `isik_delivery_once`, `isik_notice_unfanned`, `isik_idempotency_claim_key`.
- **Every isik migration starts again**, at `0001_initial` and `0002_isik_names`, one pair per app. A
  database migrated afresh makes the tables under their new names and `0002` does nothing. A database
  migrated by an earlier isik already recorded an `0001_initial` - the old one, of the same name - so Django
  takes the new one as applied, and `0002_isik_names` (`RenamedTables`, in
  `isik.django.apps.common.db.renaming`) brings it over: isik's old tables renamed, their constraints and
  indexes with them, the tables of a version it never ran made (0.42.0's devices and push deliveries, say),
  and the app's triggers installed again, since a trigger's function names the tables it reads. Rows are
  kept. Postgres's own names for a primary key and the like keep the old table's, as whenever Django renames
  a table. A model you own keeps its table; its index names follow its table now (`<table>_unfanned`,
  `<table>_unfinished`, `<table>_due`), and `makemigrations` writes the rename.
- An idempotency claim's `UNIQUE (claimed_by, key)` is added to every concrete claim when it's prepared,
  named `<table>_key`, rather than declared in the abstract base's `Meta` as
  `%(app_label)s_%(class)s_key` - a claim whose `Meta` doesn't inherit the base's can no longer lose it.
  A claim you own gets a migration renaming it.
- isik's concrete models declare `class Meta(<base>.Meta)`.
- `track_events()` names a model's event table after its table, `<table>_event`, unless `meta={"db_table": ...}`
  names it - pghistory's own name was the model's, the app label repeated (`organizations_organizationoverridesevent`),
  and stayed put when the table it records was renamed. `object_stream_index(table)` takes the event table and
  names the index `<table>_stream`, fitted inside Django's 30 characters, where Django named it before.
  `makemigrations` writes a table rename and an index rename for every tracked model - and orders the table
  renames **after** the trigger operations, so the context-field trigger is created on a table not yet renamed
  and `migrate` fails. Move the `AlterModelTable` operations to the top of the migration.

## [0.42.0] - 2026-10-30

### Added

- A push channel in `isik.django.apps.notifications` (`isik[push]`): each active device of each user a notice
  reaches gets a delivery, sent straight to APNs or FCM over HTTP/2 - no middleman, no SDK. `PUSH` holds each
  service's credentials; the provider and access tokens are kept per worker, and one HTTP/2 client serves it.
  - `Device` (audience app, `ISIK_NOTIFICATIONS_DEVICE_MODEL`, base `AbstractDevice`) - platform, token,
    environment, app id; one row a token. `PushDelivery` (`ISIK_NOTIFICATIONS_PUSH_DELIVERY_MODEL`).
  - `register_device()` - made, or moved to whoever registers it and woken - and `forget_devices(user)`.
  - `DeviceViewSet`: list, register (no key), forget (no `If-Match`).
  - A kind's `push=PushContent(private=, data=, collapse=, ttl=, badge=)`, each data field with a
    `PushDataField(reason=...)`.
  - A dead token (APNs 410, `BadDeviceToken`, `DeviceTokenNotForTopic`; FCM `UNREGISTERED`, an invalid
    token) deactivates its device; a refusal of the credentials never does.
  - `isik.E014` refuses a kind sent on push with no credentials, and a push carrying what the snapshot doesn't.
- `Check.IDENTIFIERS` (`isik.E018`): a table, column, constraint or index name of the project's models longer
  than the 63 characters Postgres keeps is refused at startup, rather than cut by Postgres without a word.
- `fitted_name(table, rule)` in `isik.django.apps.common.db` - the name every generated constraint now takes.

### Fixed

- A generated constraint name past 63 characters - a features overrides' `<table>_<setting>_forced_exactly` on a
  long table, a ledger or audience `<table>_once` - was cut by Postgres, losing the setting and the rule. The
  table gives way instead, to a digest: `organizations_orga_0c73f618_allow_platform_login_forced_exactly`.

### Changed

- A holder's features and overrides are asked for only when a read needs them, and not at all when the holder
  was loaded with them: an overrides row by `select_related`, grants by `prefetch_related` (counting only those
  in force). `forget()` drops those too. An unsaved holder asks nothing.
- A force refusal names its source's label, where it has one.

### Breaking

- A `ForceSource` is a `str` subclass, as a `FeatureName` is, rather than a dataclass: a force's stored source
  compares equal to its declaration. Its attributes are unchanged; two sources compare by name alone.
- A generated constraint name longer than 63 characters is a new name - the overrides', the ledger's and the
  audience's, and a column's validators and choices constraints, which kept their front and hashed their end.
  `makemigrations` writes the rename; a name that already fit is unchanged.

## [0.41.0] - 2026-10-29

### Added

- `isik.django.apps.features` (label `isik_features`): features granted to a holder, and settings the holder
  chooses within them that staff can force. The holder is `ISIK_FEATURES_HOLDER_MODEL` - the user by default,
  an organization where a project has them.
  - `declare_feature()`, mirrored into a catalog that refuses a delete; grants (`grant()`, `revoke()`,
    `has_feature()`) are a ledger the database keeps append-only, a revoke written once.
  - `declare_setting(name, field, default, feature=, without_feature=, own=, holder_may_change=)`: what a
    missing feature does is the setting's own (`Default()`, `Fixed(value)`, `AtMost(n)`, `AtLeast(n)`), the
    holder's own value lives on the project's overrides model or, with `OnHolder("field")`, on the holder
    itself - read there as it's in force with `OnHolder("field", resolved_as="name")` - and
    `holder_may_change=False` makes one the holder reads and only staff set.
  - `effective()` resolves forced → feature missing → limited → own → default, cached per holder, and
    `effective_expression()` gives the same answer in SQL. `set_setting()`, `force_setting()` and
    `release_setting()` write it; a force keeps the holder's own value for its release, and
    `release_everything_forced_by()` lifts every force one source made.
  - The overrides model is the project's (`AbstractOverrides`, `ISIK_FEATURES_OVERRIDES_MODEL`), each
    declared setting adding its columns and their constraint; it has to be history-tracked.
  - `setting_changed` and `feature_changed` signals; `sweep_boundaries()` (a beat task merged by
    `features.schedule.merge_beat_schedule(app)`, and `manage.py features --sweep`) tells each grant
    boundary crossed with no write - as of its own moment, in order, and once: what a grant moves as it's
    written, `grant()` tells.
  - The holder keys' `on_delete` is `ERASE`: deleting a holder erases its grants, overrides and their history
    in the delete's transaction; `erase_holder()` erases them without the delete. A project refusing a
    holder's delete declares its key `PROTECT`.
  - `HasFeature("name")` for DRF and `requires_feature("name")` for services.
  - `FeatureViewSet` and `SettingViewSet`: each setting typed, labelled and explained (`origin`, `chosen`,
    `may_change`, `requires_feature`, the forced reason where its source shows it), a PATCH under one ETag per holder - a
    "defaults" one before the first write - and a setting's own `request_policies`.
  - The system check `isik.E017` (`Check.FEATURES`).
- Force sources, `isik.django.apps.common.forcing.declare_force_source()`: who forces a value, with what it
  allows on the source - `operator_may_release`, `reason_floor`, `shows_reason_to_holder`. The features app's
  settings and notifications' forceable subscriptions take them.
- Forceable notification subscriptions, an optional base: `AbstractForceableSubscription`, with
  `force_subscription()` and `release_subscription()`. Who gets a notice is then a forced variant, a forced
  kind, their own variant, their own kind, the policy. `SUBSCRIPTION_FORCED_KIND` names the kind telling
  the person. The default `AbstractSubscription` is unchanged.
- Kinds say what they are: `declare_kind()` and `notifies()` take `label`, `description`, `title` and
  `message`; an inbox item reads its `title` and `message` rendered from its snapshot in the request's
  language - a callable one given the snapshot and the item's variant.
- `NoticeKindViewSet`: every active kind, mandatory ones too, with its label, policy, variants, channels,
  `may_change`, what the caller gets now (`enabled`, `enabled_variants` - the fan-out's own answer, from the
  new `pipeline.gets()`) and whether it's forced for them (`forced_enabled`, also on a subscription) -
  `KINDS_VISIBLE` and `NOTICE_KIND_FIELDS` say what a caller sees.
- `isik.django.drf.error_handling.refusal(message, code=)`, a `409` carrying its code.

- **Breaking:** the subscription viewset's `kinds/` action is gone - `NoticeKindViewSet` answers which kinds
  there are, and a client filters on `may_change` for the ones a person chooses.
- **Breaking:** `subscribe()` refuses a `MANDATORY` kind (`KindIsMandatory`, code `kind_mandatory`), and the
  REST create answers it `409` - a row there was a choice nobody could make. `KindIsMandatory` and
  `SubscriptionForced` are `SubscriptionRefused`s - `ValueError`s, as its other refusals are - carrying a
  `code`.
- **Breaking:** the system check `isik.E016` (`Check.LABELS`) refuses a kind, feature or setting with no
  `label`, and an inbox kind with no `message`. Give them, or set the check's severity in `ISIK_CHECKS`.

### Fixed

- A notice's snapshot is stored as JSON carries it: `raise_notice()` given a UUID or a datetime - a UUID user
  key, say - failed to serialize it. A key or a time is kept as text, as a trigger's snapshot keeps one.
- A model swapped out for the project's own registers no concurrency relation locks: it has no table, and the
  model its keys point at may not be in a migration's state yet - which failed `migrate` with "app isn't
  installed" where the project's own model came in a later migration.

## [0.40.0] - 2026-10-29

### Added

- `isik.django.drf.error_handling.exception_handler`, for `REST_FRAMEWORK["EXCEPTION_HANDLER"]`: an error
  with one message carries its code beside it, `{"detail", "code"}` - the shape request policies and
  preconditions already answer with - so a client tells two refusals apart by their code. Validation
  errors keep DRF's shape.
- `HistoryContextMiddleware`'s optional context keys take `"build"`, from `HISTORY_CONTEXT_BUILD` - the
  build itself, a commit say, beside `"version"`: one version can be many builds.

- **Breaking:** the system check `isik.E015` (`Check.TRUNCATE_PROTECTION`) refuses a model whose rows a
  `pgtrigger.Protect` keeps from being deleted while nothing refuses a TRUNCATE of its table - which
  empties it at once. Add `ProtectTruncate` beside the delete protection. A condition on the delete
  protection can't carry over - a TRUNCATE has no row to read - so its twin refuses the whole table.

### Fixed

- `NoticeKindPolicy` refuses a TRUNCATE as it refuses a delete - a notice outlives its kind, and emptying the
  table would orphan every one (migration `isik_notifications.0002`; a project owning the model gets the
  trigger through the base, and drops one it declared itself).
- `SubscriptionViewSet`'s create is DRF's own `CreateModelMixin.create`, writing through `subscribe()` in
  `perform_create`, so drf-spectacular reads its request body rather than inferring it from a method it
  can't read.
- A test holds that no viewset mixin of isik's overrides `get_serializer`: doing so turns drf-spectacular
  onto calling it for every view during schema generation, with no request for a serializer context to
  read.

## [0.39.0] - 2026-10-28

### Added

- A setting's `prompt=` also takes the function that asks its question, for a question isik's prompts
  can't ask - one that redraws as you type, say. `prompt(question, default)` gets the question with its
  limits and returns the value. It runs after `before_ask`, the answer is checked like any other and
  asked again past a hard limit, and options, variables, `required` and the order of questions are as
  for any setting. A class's `prompt` still takes only a `Prompt`.

### Fixed

- pytest runs again in a project with isik but no Django - one using `isik[cli]` alone. 0.38.0's pytest
  plugin, which pytest loads wherever isik is installed, lived in `isik.django`, whose import requires
  Django; it's `isik.pytest_plugin` now, and still does nothing without the notifications ledger.

## [0.38.0] - 2026-10-28

### Added

- **`isik.django.apps.notifications`** and **`isik.django.apps.notifications.audience`** (the
  `notifications` extra): notices written by a trigger in the transaction that made the change, fanned
  out by Celery tasks into deliveries on the in-app inbox, email and webhooks, each tried until it's sent.
  - **Kinds.** `declare_kind()` declares the vocabulary in one place and returns a `KindName`.
    `@notifies(KIND, on=..., ...)` gives a trigger-sourced kind its behavior, on the model it watches; `on` is
    required. An application kind gets its audience and policy from `declare_kind()` and is raised with
    `raise_notice()`. Each kind has:
    - an allow-listed `snapshot`
    - optional `variants`
    - an audience
    - a `Policy` (mandatory, default on, default off)
    - a `Scope`

    The declarations are mirrored into `NoticeKindPolicy` after every migrate; a kind is retired, never
    deleted.
  - **Audiences** are an open protocol (`recipients(notice)`), given as an instance or a class, with `Field`
    and `Subscribers` built in. Subscriptions hold only deviations from a kind's policy, for every variant
    or one, guarded in the database (`VariantGuard`).
  - **Webhooks:**
    - signed `t=...,v1=...` in `X-<PROJECT_NAME>-Signature`, with a second `v1=` while a secret is
      rotated out
    - the delivery's id as their `Idempotency-Key`
    - retried on a backoff for `RETRYABLE_STATUSES`
    - an endpoint failing too often is parked (`endpoint_parked`)
    - owned endpoints (`ENDPOINT_OWNER_FIELD`) hear only their owner's notices; a check holds the REST
      views' `owner_field` to the same, and `isik.W008` warns of an endpoint model keyed to the user model
      with it unset
    - a webhook reaches only public addresses unless `ALLOW_PRIVATE_TARGETS` says otherwise, checked
      where it's connected; redirects aren't followed; an optional `WEBHOOK_PROXY`
    - responses read to a size and time limit
  - **Email** goes through a hook, always in the recipient's language. By default it renders templates by
    kind, plain text unescaped, over `EMAIL_CONTEXT`'s shared context. A second sender renders MJML.
  - **Partitions** let a project split its data - a schema per tenant, say:
    - settings: `PARTITIONS`, `IN_PARTITION`, `PARTITION_EXISTS`
    - each kind's partition is read through a resolver (`Constant`, `Column`, `Follow`, `Connection`,
      `Expression`), the kind's own or `DEFAULT_PARTITION`
    - a cross-partition kind scatters into `FanOutShard`s
    - work for a partition that's gone is abandoned with that reason
  - **Reliability:**
    - a notice that can't be fanned out is set aside as a shard, so it never blocks the queue
    - a worker finishes only its own claim
    - the reaper abandons what's spent
    - pruning runs in batches
  - **Manual retries:** `retry_delivery()` sends an abandoned delivery again, as a new run.
  - **Who acted:** each notice records `actor_id` from its history context (`ACTOR_CONTEXT_KEY`), and the
    `context` keys `NOTICE_CONTEXT_KEYS` names beside it; the inbox item carries both, and no shipped
    serializer or webhook shows them.
  - **Recorded email:** `record_email()` records an email its caller sends itself - a password reset - as a
    notice of a `Source.RECORDED` kind and its delivery. `send()` is called first, and nothing after it can
    stop the email; the message itself is never kept. A retrying sender passes `key=`, and its tries are one
    delivery's attempts.
  - **Every model is the project's to own:** all twelve - the ledger's eight and the audience's four - are
    swappable, each with an abstract base whose rules (triggers, constraints, indexes) follow it to the
    project's table. The ledger protects itself: frozen notices, a write-once `fanned_out_at`, append-only
    attempts, no `TRUNCATE`.
  - **Migrations:** a trigger writes nothing until its kind's policy row exists, so a data migration writing
    a watched row needs no dependency on the ledger; `isik.W009` reports a declared kind with no row.
  - **Configuration and checks:** `ISIK_NOTIFICATIONS` configures it. The system check `isik.E014`
    (`Check.NOTIFICATIONS`) refuses a setting or declaration that can't work, `isik.W004` reports a declared
    kind that was retired, and `isik.W005` a snapshot field that looks secret - each one carried only with a
    `SensitiveSnapshotField(reason=...)`.
  - **Tools:**
    - `schedule.merge_beat_schedule(app)` and `beat_schedule()`, importable from `celery.py` before Django is set up
    - without a beat: `FanOutAfterWritesMiddleware`, `FAN_OUT_AFTER_TASKS`, and `manage.py notices --work`
      for a cron (fan-out, reaper, prunes); `isik.W006` warns when nothing starts a fan-out, `isik.W007`
      when webhooks would be sent inside the writing request
    - `manage.py notices`
    - `oldest_unfanned_notice_age()` for health checks
    - optional REST views: `InboxViewSet`, `SubscriptionViewSet`, `EndpointViewSet` and `DeliveryViewSet`,
      scoped by an `owner_field`
- **`ProtectTruncate`**, a trigger refusing `TRUNCATE`, with `allow_truncate()` and
  `flushing_through_truncate_protection()` in `isik.django.apps.common.db`, and a pytest plugin that lets a
  `transaction=True` test's flush through whenever the notifications ledger is installed.

## [0.37.0] - 2026-10-27

### Added

- **`AnyChange`, `AnyDontChange`, `AllChange` and `AllDontChange`** in
  `isik.django.apps.common.db.conditions`: pgtrigger's (and pghistory's) change conditions, leaving a
  model's `version` and `updated_at` out of what they compare.
- **The system check `isik.E013`** (`Check.KEPT_FIELD_CONDITIONS`) refuses a trigger condition comparing
  `version` or `updated_at`, which sees every change as one to them - an AFTER trigger comparing every
  column excepted.
- **`touch_rows(queryset)`** moves the rows' `version` and `updated_at` for a change the row doesn't
  show, and **`database_kept_fields(model)`** names the fields the database keeps.

### Changed

- **Breaking:** `bump_version` and `stamp_updated_at` move `version` and `updated_at` only when the write
  changes the row - another column, or a kept field written forward. A write changing nothing leaves
  them where they were, so the ETag stays and pghistory's update event records nothing; before, every
  UPDATE moved them and recorded an event. They still fire on every UPDATE, holding the fields where
  the row had them, so a stale value an instance saves back can't take them backwards. Code relying on
  a `save()` to move them should change a field or call `touch_rows()`. Every model with them gets a
  migration for the new trigger SQL.
- **Breaking:** `version` and `updated_at` have reworded `help_text` and `db_comment`, so every model with
  them gets an `AlterField`. Django changes a column's comment with `ALTER COLUMN ... TYPE` too, which
  Postgres refuses on a column a trigger's condition names - regenerate migrations instead.
- **Breaking:** `assert_concurrency_field_changes()` proves a write can't choose the token: an older one
  written must not take, and a newer one written must move it to a value of its own. It no longer saves
  the instance, and a test counting the writes it made (`version == 4`) now sees two that moved it.
- The column strategy's `bump_<relation>_owner` trigger moves the owner's first kept field forward
  instead of updating it to itself - a migration for each.

## [0.36.0] - 2026-10-26

### Added

- **`model=` on `votes()`, `comments()`, `notes()` and `bookmarks()`** binds a model the project wrote - a
  class or `"app_label.Model"`, written before or after its host - instead of building one. It's checked
  once registered against what the maker reads of it (its fields, its key to the host, its unique field
  sets), with every problem raised in one `ImproperlyConfigured`. The options that describe a built model
  are refused beside it. **`tags(tag_model=..., through_model=...)`** does the same for a tag pool - which
  several hosts can then share - with **`AbstractTag`** as a base for the tag model.
- **`with_feedback(queryset, user)`** annotates a host's rows with each attachment's `_score`, `_up`,
  `_down`, `_mine` (votes), `_count` (comments, bookmarks), `_mine` (bookmarks) and `_mine_count` (notes) -
  one subquery each, so a list is one query. **`ranked(queryset, Post.votes, by=...)`** orders by
  `score`, `wilson` (the lower bound of the 95% Wilson interval) or `controversial`, computed in the query.
  **`VotesField`, `BookmarksField`, `CommentCountField` and `NoteCountField`** read them in a serializer.
- **`VoteActions`, `BookmarkActions`, `CommentActions` and `NoteActions`** add a host's feedback routes to
  its own viewset - `PUT`/`DELETE {id}/vote/` and `{id}/bookmark/`, a page of `{id}/comments/` and
  `{id}/notes/` with create, edit and delete - fetching the host with the view's own `get_object()`,
  checked with `feedback_permission_classes`, and exempt from isik's write guards where they don't apply.
- **Threaded comments**: `comments(threaded=True, max_depth=..., track_edits=True)` adds `parent` and
  `edited_at` - a bound model has them by having the fields - with `UserCommentMixin.reply()`,
  `edit_comment()` and `delete_comment()`, `reply_count`, and `?parent=` / `?top_level=` on the comments
  route. Threads come back flat.
- **`with_tag_usage(queryset, field)`** and **`TagUsageField`** - tag usage counts as one subquery;
  `generic_tag_serializer()`'s `usage_count` reads them.
- **`schema_actions` and `schema_list_actions`** on a view tell isik's `AutoSchema` an action's request,
  response, status and parameters, and which GETs answer with a page - read when the schema is
  generated, unlike `@extend_schema`.

### Changed

- **Breaking: a `base_model`'s Meta reaches the model a maker builds** - its `ordering`, `indexes`,
  `constraints` and the rest, which were dropped. A project whose base declares Meta options gets a
  migration for them.
- **Breaking: `extra_fields` can't replace a field the maker builds** - an extra field named `value`,
  `body`, `user` or the host key raises `TypeError` instead of silently replacing it.
- **Breaking: generic_tag_serializer()'s `usage_count` is a `TagUsageField`**, not a
  `ModelRelatedCountField` - the same count, read from `with_tag_usage()` when the queryset has it.
- `user_related_name` is refused beside `model=` and needed without it, with a message saying so.

### Fixed

- **`TaggableMixin.remove_tag()`** normalizes the name as `add_tag()` does, so a tag added as `"Python"`
  under `normalize=str.lower` is removed by `"Python"` too.

## [0.35.1] - 2026-10-25

### Fixed

- **A current value a caster makes into None** - `"any"` for no limit - is kept as that value, and as its
  question's default, instead of reading as no current value and giving way to the default. Its question
  shows it by its own text - `Uses [any]` - and Enter keeps it, a required question's too, instead of
  asking again.

## [0.35.0] - 2026-10-25

### Added

- **`options(errors=ErrorStyle.MESSAGE)`** shows a value the command can't use as its message alone, on
  stderr with exit code 2, instead of click's usage error. `ErrorStyle.USAGE` stays the default.

## [0.34.0] - 2026-10-25

### Added

- **`Requirement` - how much a rule asks of an opt-out**: `STRICT` (a reason over the floor, the default),
  `OPTIONAL` (no reason, or the slot's plain opt-out value: `exempt_from_registry=True`,
  `{"destroy": True}`, a setting's `question=False`), or `OFF` (a check asks nothing; refused for a rule
  whose exemption changes behavior). A rule's owner gives the default, `exemption_class(...,
  requirement=...)`, and a project sets any rule's level, its own or isik's, in `ISIK_EXEMPTIONS` or with
  `exemption_requirements()`. A project's checks honor it through `opted_out()` and `enforced()`. A
  plain opt-out is still made into an exemption, listed and counted. An exemption is always truthy
  unless its type shows as something else.
- **`isik.cli.is_interactive()`** - whether the running command asked its questions, for the decisions it
  makes itself afterwards.
- **`HelpFormat(default_separator=..., option_file_help=...)`** - the text between a description and its
  default, and the help of a `--x-file` option, each worded the app's own way.

### Changed

- **A view's exemption maps are copies once its class is made**: `precondition_exempt_actions`,
  `idempotency_*_actions`, `unguarded_fields` and the like hold the same exemptions, with any plain opt-out
  made into its exemption, but they're no longer the dict the class body wrote.

### Fixed

- **`options()` on a click group** keeps the group's `Commands:` section in `--help`.
- **A questionary question with an unset default** shows its `shown` text in the question -
  `Lock page [the server's]` - rather than typed into the answer, where it had to be deleted first. A
  flag with an unset default says so in its question too, in either prompt style.

## [0.33.0] - 2026-10-25

### Added

- **`isik.common.settings`** - settings declared once, as class attributes, with no dependencies:

  ```python
  class Backup(Settings, prefix="BACKUP_"):
      level = Setting(int, "Compression level", default=3, min=1, max=22, soft_max=19)
      password = Setting(str, "Encryption password", secret=True, default="")
  ```

  A `Settings` subclass is a frozen dataclass, made in code or `from_env()`, and each value knows its
  `source()`. Values come from option, environment variable (and `_FILE`), answer, current value, then
  default. Settings can have:

  - hard and soft limits;
  - lazy and `UNSET` defaults;
  - conditional settings (`only_when`, `ask_when`) and relations (`requires`, `excludes`);
  - `check()` across settings, run on every instance;
  - groups, including over a plain dataclass (`Group.from_dataclass`), selectors that pick a group, and
    constants;
  - messages a class can reword.

  An opt-out is an exemption with a reason: `NoOption`, `NoEnv`, `NoQuestion`, `AskedAtUse`,
  `ReplacedByFlow`. A class's `NoEnv` covers every group it nests. Two settings that would share an
  option or a variable, `_FILE` and `--no-x` forms included, are refused when the class is defined.
- **`isik.cli`** (the new `cli` extra: click, questionary) - `@options(Backup)` puts a class's settings
  on a click command:
  - **Options:** `--x/--no-x`, repeatable, bare-valued, `--x-file`. A selector's chosen group decides
    the options, read before parsing.
  - **Questions:** asked per policy (`terminal_unless_no_input()` with `--no-input`, or
    `no_option_given()`), in click's or questionary's style per setting.
  - **Help:** `HelpFormat` lays it out.
  - **`isik.cli.testing`:** `assert_reachable()` (every setting by option, variable and question, in
    every selector combination, and no plain click options), `answers()`, `questionary_io()`,
    `settings_table()` and `assert_docs_current()`.
- **`natural_boolean`** - a caster taking yes/no, on/off, true/false and 1/0, in any case.
- **`py.typed`** - editors and type checkers read isik's own annotations.
- **`config(environ=..., files=True)`** - reads a given mapping instead of `os.environ`, and `KEY_FILE`
  as the file holding KEY's value. Files are off by default, since a schema may have a `KEY_FILE`
  setting of its own.

## [0.32.0] - 2026-10-24

### Added

- **`HistoryMixin.history_serializer_bases`** - serializer classes mixed into the history serializer a
  view builds, for fields every row shows that isik doesn't (an actor's label, resolved once per page
  through `history_page_context()`). The class keeps the built one's name and is cached with it under
  `history_serializer_cache_key()`, so a project no longer rebuilds or caches it beside isik's. Over
  several streams, a field it adds keeps its own nullability - only the owner's fields are null on
  another stream's row.

## [0.31.0] - 2026-10-24

### Fixed

- **`HistoryMixin`'s `actor` filter over an `actor` `ContextField` follows the column's type.** 0.30.0
  typed the JSON `actor` filter after the user model's pk, but the `ContextField` branch - the one
  `context_field_filter()` recommends - stayed a number, so `?actor=<uuid>` was refused for a UUID-keyed
  actor. `context_field_filter()` without `filter_cls` now takes django-filter's filter for its column's
  own type, a foreign key's being that of what it points at.
- The idempotency mixin's docs, garbled since 0.29.0 where the `idempotency_replayed_header` row ran
  into the paragraph after it.

### Changed

- **Breaking: `ISIK_CHECKS` is written with enums, never strings.** `Check`, `CheckOption` and `Severity`
  (`isik.django.apps.common.checks`) name each check, each option and each severity:

  ```python
  ISIK_CHECKS = {Check.DOCUMENTATION: {CheckOption.SEVERITY: Severity.WARNING}}
  ```

  They're plain `Enum`s, so a string never stands in for one: a string key, option or severity is an
  error, `isik.E012`, naming the member to write - `ISIK_CHECKS names 'documentation' as a string - write
  Check.DOCUMENTATION.` A project replaces each string in its `ISIK_CHECKS` with the member of that
  name. `check_options()` and `isik_check()` take a `Check`, and `check_options()` returns a dict keyed
  by `CheckOption`.

## [0.30.1] - 2026-10-24

### Fixed

- **`DeadSessionCookieMiddleware` no longer deletes a live session's cookie.** It deleted the cookie on
  any 401/403 to a request that wasn't signed in - and a sign-in halfway through (a second factor, a
  re-authentication, a provider sign-up) answers 401 while its session holds the step to come back to,
  so the second step could never complete. A cookie is now dead only when its session is no longer in
  the configured `SESSION_ENGINE`'s store - `session_exists(key)`; a signed-cookie session exists while
  its cookie still loads.

### Added

- The `documentation` check (`isik.E010`) takes `inherited_from_libraries`: `True` by default, so every
  field is checked as before; `False` leaves out the fields a model inherits unchanged from an installed
  library's abstract base - `AbstractUser`'s, an OAuth application's, a tenant mixin's - whose
  description is the library's to write. A field the project declares again is still checked.
- `is_library_path(path)` (`isik.django.apps.common.project`).

## [0.30.0] - 2026-10-23

### Added

- **isik's system checks are tuned or turned off by name in `ISIK_CHECKS`.** Each check has a name
  (`idempotency`, `documentation`, ...) and takes `enabled`, `severity` (`"error"` or `"warning"`), and,
  by what it reads, `urlconfs` (every urlconf the project serves by default) or `apps` (the project's
  own apps by default). A `urlconfs` leaving a served urlconf out is a warning, `isik.W003`, naming it;
  a name or option that doesn't exist is an error, `isik.E012`. See `docs/django/apps/common/checks.md`.
- **New system checks, on by default:**
  - `isik.E005` (`idempotency`): a routed write that honors no `Idempotency-Key`.
  - `isik.E006` (`singletons`): a `FlattenedSingletonRelatedMixin` declaration no unique constraint
    proves.
  - `isik.E007` (`preconditions`): a routed write to one object that asks no `If-Match`.
  - `isik.E008` (`history_indexes`): an event model with a `pgh_obj` but no `(pgh_obj, -pgh_id)` index.
  - `isik.E009` (`exemptions`): an exemption call or type loading the project didn't see - what
    `manage.py exemptions` fails on, now at `manage.py check` too.
  - `isik.E010` (`documentation`): a field of the project's own models without `help_text`, or without
    `db_comment` where it has a column. An `Exemption` given as either answers for it; `exemption_types`
    narrows which.
  - `isik.E011` (`not_atomic`): a routed view served outside `ATOMIC_REQUESTS` (`non_atomic_requests`)
    without saying why.
- **`not_atomic(reason, using=None)`** (`isik.django.apps.common.atomic`) - `non_atomic_requests` with
  its reason, a `NotAtomic` exemption (rule `isik.not-atomic`), on a function view or a class-based
  view's class.
- **`FlattenedSingletonRelatedMixin`** and `SingletonRelated(accessor, match, attribute,
  on_empty="delete")` - one row among a parent's many related ones (the primary domain), read as a field
  of the parent and written through to it: the matching row is locked and saved narrowly, created from
  `match` when missing (a lost race is a 400), and deleted, cleared or refused on an empty value.
- **A history built from several streams.** `HistoryMixin.history_also = {key: HistoryStream(model,
  path=..., serializer=...)}` takes other models' events into an object's history, each row shown
  through its own stream's serializer and carrying `part`, `subject_id`, `subject_label` and `detail`
  (`history_detail = {key: (foreign key, attribute)}`). Scoped to the declared paths, ordered by time,
  filtered by `part` and `object_id`, refused when first routed if a declaration can't be served
  (`history_part_problems(view)`), and documented without a drf-spectacular warning.
- `HistoryMixin.history_page_context(rows)` - what a page's rows need resolved once, handed to the
  serializer as `context["history_page"]`; `history_serializer_cache_key()` - a serializer per key.
- `track_events(trackers=..., condition=..., append_only=...)`; `context_fields_trigger()`, public;
  `history_index_problems()`.
- `uuid7()` and `new_primary_key()`: `UUIDPrimaryKeyModel.id` defaults to the function
  `ISIK_PRIMARY_KEY_DEFAULT` names (`"uuid.uuid4"` unless set).
- `generated_models(kind=None)` and `mark_generated()`: the models isik generates (`"event"`, `"maker"`,
  `"lock"`), each marked `isik_generated`.
- `enum_name_overrides(own=None)` (`isik.django.drf.spectacular`) - a lazy `ENUM_NAME_OVERRIDES` naming
  the generated models' enums, so their `value` and a project's don't collide; the project's own win.
- `SpectacularAPIView` (`isik.django.drf.schema_views`) - the schema in `ISIK_SCHEMA_LANGUAGE`, whatever
  the request's language.
- `AutoSchema` documents `Idempotency-Key`, and an idempotent operation's 409 and 422.
- `DeadSessionCookieMiddleware` - a 401/403 to a request with a dead session cookie deletes it and says
  so in `Session-Expired` (`DEAD_SESSION_HEADER`).
- `HistoryContextMiddleware` offers `version` and `request_id`, named in `HISTORY_CONTEXT_KEYS`.
- `HistoryContextTask.dispatch_on_commit` (or `HISTORY_TASK_DISPATCH_ON_COMMIT`) - sent once the
  dispatching transaction commits.
- `RequestPolicy.succeeded(request, view, response)` - runs on a 2xx to a request the policy allowed.
- `MatchModeFilter` - a list of values over a to-many relation, matched by any or all of them.
- `reading(request)`, `ReadOnly`'s predicate.
- `with_python_defaults(instance)` - an unsaved instance's `db_default` fields given their values in
  Python.
- `project_app_configs(labels=None)` - the installed apps that are the project's own.

### Changed

- **Breaking: `BaseModelViewSet` carries `IdempotencyMixin` and `PreconditionMixin`.** Every model
  viewset's writes ask an `Idempotency-Key` (POST, PUT, PATCH, DELETE), and its writes to one object an
  `If-Match`. A project must:
  - turn on `ATOMIC_REQUESTS` and install an idempotency claims app
    (`isik.django.apps.idempotency.by_reference` or `.with_body`);
  - take `IdempotencyMixin`/`PreconditionMixin` out of the bases of its `BaseModelViewSet` subclasses -
    naming either again is an MRO error;
  - give a view that mustn't ask them `idempotent_methods = ()` / `precondition_methods = ()`, or exempt
    its actions in `idempotency_exempt_actions` / `precondition_exempt_actions`;
  - send both from its clients. A write without a key is now a 400 before an object permission's 403.
- **Breaking: `IdempotencyMixin.idempotent_methods` is POST, PUT, PATCH and DELETE** (was POST): a retried
  update or delete replays its first answer rather than running again. `idempotency_coverage()`'s default
  follows.
- **Breaking: `IDEMPOTENCY_LOCK_TIMEOUT` defaults to 10 seconds** (was unbounded): a retry waiting on a
  first request that holds its claim longer gets a 409 (`idempotency_key_in_flight`).
- **Breaking: `PRECONDITION_IGNORES_WEAK_TAGS` defaults to False** - RFC 9110's strong comparison, where
  `If-Match: W/"..."` never matches. Turn it on where something between server and client weakens the
  tag (`GZipMiddleware`, nginx's gzip).
- **Breaking: a 412 shows `current` and the `ETag` only to a caller who may read the row** - the view's
  `retrieve` permissions, `get_queryset()` and filters, and object permissions. Otherwise `current` is
  null and there's no `ETag`.
- **Breaking: a request policy's refusal body is `{"detail": ..., "code": ...}`** (was `{"detail"}`).
- **Breaking: the common app's label is `isik_common`** (was `common`), freeing `common` for a project's
  own app. A project naming it by label (`apps.get_app_config("common")`) names `isik_common`. It has no
  models or migrations.
- **Breaking: `UUIDPrimaryKeyModel.id`'s default is `new_primary_key`** (was `uuid.uuid4`). Run
  `makemigrations`: one `AlterField` per model, changing nothing in the database.
- **Breaking: a `ContextField` named like a field the history tracks is refused** (`ImproperlyConfigured`)
  - the event model held the context's value where the row's own was.
- **Breaking: isik's system checks run the new checks, as errors, on every project.** Fix what they
  report, or turn a check off in `ISIK_CHECKS`. The `documentation` check (`isik.E010`) is the one most
  projects will meet first.
- **Breaking: `PreconditionMixin` no longer overrides `get_serializer()`** - which made drf-spectacular
  read every view's serializer through it - and `precondition_serializer` is gone. A create's row is read
  from the response's serializer.
- **Breaking: `_context_fields_attrs_and_trigger()` is `context_fields_trigger()`**, and a view's
  history serializers are cached in `_history_serializer_classes` (was `_history_serializer_class`), one
  per `history_serializer_cache_key()`.
- `routed_actions()` leaves out a router's action whose method the viewset's `http_method_names`
  refuse - a 405 before it runs - so no coverage reports it.

### Fixed

- `HistoryMixin`'s `actor` filter follows the user model's pk: a UUID pk was compared as a number and
  every value refused.

## [0.29.1] - 2026-10-23

### Fixed

- **A proxy of a `DatabaseTimestampsModel` or a `VersionedModel` no longer fails to load.** isik
  registered the timestamp and version triggers on every concrete subclass, and a proxy is one - so it
  registered them a second time on the table the proxy shares with its concrete model, and pgtrigger
  refused the duplicate names (`Trigger name "protect_created_at" already used`). That broke any
  project proxy of a `BaseModel`, and every reverse relation in `concurrency_relations` to a `BaseModel`
  pointing at its owner, whose lock lives on a proxy of that model. A proxy now registers none: its
  table's triggers are its concrete model's.

## [0.29.0] - 2026-10-23

### Added

- **`concurrency_relations` covers a foreign key or one-to-one pointing at the model.** Name it by its
  accessor - `discount_set`, or its `related_name`. Its rows are the pointing model's own, every field of
  each, so adding, editing or deleting one moves the version, under every strategy. Rows pointing at a
  model never moved its `updated_at`, so `If-Match` on a write to them compared a version that couldn't
  change. Each gets the lock (or, for `"column"`, bump) trigger on its own table, from a proxy in the
  owner's app, registered whichever of the two models loads first. `assert_concurrency_field_changes()`
  takes a function making one such row for the instance it's given, creates it and deletes it. A reverse
  many-to-many isn't one: name it on the model that declares it.
- `UnguardedField`, `NoIdempotencyKey`, `NoReplay` and `RequestPolicyExemption` exemption types, and
  `RequestPolicy.exemption_type` for a policy to name a type of its own.

### Changed

- **Breaking: a reason is written as its exemption type, never a bare string.** At a call site a bare
  string reads as a value to be used - an exception message, say - rather than the reason a rule is
  skipped. Every opt-out isik takes now refuses one, naming the type to write:
  - `exempt_from_registry = ViewSetRegistryExemption(reason=...)` (or `SerializerRegistryExemption`);
  - `precondition_exempt_actions = {action: NoPrecondition(reason=...)}`, and
    `precondition_unread_actions` with `NoReadableVersion`;
  - `unguarded_fields = {field: UnguardedField(reason=...)}`, and `actions_writing_no_guarded_fields`
    with `WritesNoGuardedFields`;
  - `idempotency_exempt_actions` with `NoIdempotencyKey`, and `idempotency_no_replay_actions` with
    `NoReplay`;
  - each policy's `<policy>_exempt_actions` with `RequestPolicyExemption`, or the policy's own
    `exemption_type`.

  Each value of a map is now an exemption like any other: held to its type's 40-character floor (a map's
  reasons had none), listed by `manage.py exemptions`, and counted by budgets. A request policy's are
  listed under the policy, as before. A function or decorator whose call names the rule still takes its
  reason as text - `@writes_no_guarded_fields("...")`, `@no_database_form("...")`,
  `ConcurrencyToken(field, reason=...)`. A project overriding `actions_writing_no_guarded_fields` names
  `destroy` again, as its own `WritesNoGuardedFields`.
- **Breaking: `manage.py exemptions` fails when its listing is incomplete.** A call in the project's own
  apps that loading the project didn't run, or a type it didn't import, made only a line on stderr. The
  command now exits non-zero after listing, so a CI step running it is a gate.

## [0.28.0] - 2026-10-23

### Added

- **Every write that asks `If-Match` must have a read handing out its version - system check
  `isik.E004`.** `PATCH /users/me/` could require `If-Match` while `GET /users/me/` sent no `ETag`, and
  every check was green: a client had nothing to name. A write is now paired with its read within one
  urlconf, in order:
  1. the action `precondition_read_from = {write action: read action}` names, of the same view;
  2. a GET at the write's own path whose action is in `precondition_read_actions`;
  3. the same view's `retrieve`, for a `detail=True` write.

  The read must be of the same model. Exempt a write on purpose with `precondition_unread_actions =
  {write action: reason}`, each reason a `NoReadableVersion` exemption listed by `manage.py exemptions`.
  `precondition_read_problems()` gives the same list.

### Changed

- **Breaking: a read named in `precondition_read_actions` that answers without `get_object()` is
  refused.** It sent no `ETag`, and the static check can't see that. A GET or HEAD whose action is in
  `precondition_read_actions` and that succeeds without `get_object()` having run now raises
  `ImproperlyConfigured`, as a write that skipped the check does. A view that isn't a viewset is held to
  it only where its URL names one object, and a model without a concurrency token is left alone.

## [0.27.0] - 2026-10-22

### Added

- **Two more ways for a version to cover relations, by `concurrency_strategy`.** `"computed"` is
  0.26.0's, the default once `concurrency_relations` names anything.
  - `"column"`: each relation's table gets a `bump_<relation>_owner` trigger running a plain `UPDATE` of
    the owner row. The owner's own triggers then move its token - `version`, and `updated_at` with it -
    so the ETag stays the plain token, with no subquery to read. One owner `UPDATE` per row changed,
    never a loop: the owner's triggers only assign `NEW`.
  - `ConcurrencyParts(reason=...)`: the model's `concurrency_parts()` returns what the version covers,
    hashed with the token in Python (SHA-256). Its reason is an exemption listed by `manage.py
    exemptions`. Nothing proves the method covers everything, and what it reads is locked only for the
    relations named in `concurrency_relations`.
- `concurrency_strategy(model)`. `isik.E002` refuses an unknown strategy, `"computed"` or `"column"`
  naming no relations, and `ConcurrencyParts` without a `concurrency_parts()` method.

## [0.26.0] - 2026-10-22

### Added

- **A version can cover many-to-many relations.** `concurrency_relations = ("groups", "user_permissions")`
  on a model makes its ETag an MD5 computed in SQL from its token and each relation's through rows - the
  related ids, and a custom through model's own fields - so adding a user to a group is a change a stale
  `If-Match` is refused for, while `updated_at` keeps meaning "this row's own fields changed".
  `PreconditionMixin` computes it after taking the row lock. Each relation's table gets a generated
  trigger (`lock_<relation>_owner`, on a proxy model `<Owner><Relation>ConcurrencyLock` in the owner's
  app, so `makemigrations` writes it) that locks the owner row on every insert, update and delete there,
  so a membership change can't slip between the compare and the write. The same rows always give the
  same ETag. A model naming no relations is unchanged, ETag format included.
- `with_concurrency_etags(queryset)` reads each row's ETag in the list's own query, and
  `concurrency_etag_expression(model)` is the SQL. `concurrency_etag()` and
  `current_concurrency_etag()` return the computed ETag for such a model.
  `assert_concurrency_field_changes(instance, related={name: obj})` adds, removes, re-adds and clears each
  relation and asserts every step moves the ETag.
- `isik.E002` refuses a `concurrency_relations` name that isn't a many-to-many field of the model, and the
  database check `isik.W002` warns while a relation's lock trigger isn't installed.

## [0.25.0] - 2026-10-21

### Fixed

- **A 412 no longer fails when its `current` needs a query.** `PreconditionMixin` marked the
  transaction for rollback before rendering `current`, and a transaction marked for rollback refuses
  every query after it - so a `retrieve` serializer with a many=True relation, or any field that
  queries, turned every 412 into a `TransactionManagementError` and a 500. `current` and the `ETag`
  are now rendered first.
- **`ConcurrencyTokenField` no longer fails on a lazy object.** A serializer showing `request.user` - a
  `SimpleLazyObject` - looked the model up with `type()`, which is the proxy's own class, and raised
  `AttributeError`: a 500 on `GET /users/me/`. The token, the lock, the read-back and the test helper
  now read the class through the proxy.

### Changed

- **Breaking: a write that asks for `If-Match` and succeeds without `get_object()` is refused.** The
  check runs in `get_object()`, and an action needn't call it - a `detail=False` `PATCH /users/me/`
  that loads its row itself was listed as covered by `precondition_coverage()`, yet never compared
  `If-Match`. It now raises `ImproperlyConfigured` after the fact, and `ATOMIC_REQUESTS` rolls its
  writes back, as `GuardedFieldsMixin` does for a write that skipped its guards. Fetch the row with
  `self.get_object()`, or exempt the action. A replay under `IdempotencyMixin` is left alone.
- **`isik.E002` holds only a view that asks `If-Match` of some write to a token.** A view whose every
  write is exempt - over no versioned row at all - can use `PreconditionMixin` to declare its
  exemptions for `precondition_coverage()`. Such a view sends no `ETag` and ignores `If-None-Match` when
  its model has no token, and `AutoSchema` documents none.
- `has_concurrency_token(instance)` (`isik.django.apps.common.db.concurrency`).

## [0.24.0] - 2026-10-21

### Added

- **Optimistic concurrency: `PreconditionMixin`** (`isik.django.drf.viewsets`), RFC 9110's `ETag` /
  `If-Match`. A page loaded before someone else saved could send its write anyway, and the second write
  silently replaced the first. Now `retrieve` sends the row's version as a strong, opaque `ETag`
  (`If-None-Match` naming it gives 304), and PUT, PATCH, DELETE and a `detail=True` POST need
  `If-Match` - 428 without it, and 412 with a stale one:
  `{"detail", "code": "precondition_failed", "current"}`, `current` the row as `retrieve` shows it,
  with its current `ETag`. The comparison runs in `get_object()`, after authentication, permissions
  and the 404, with the row locked (`SELECT ... FOR UPDATE`) and read again, so two writes made
  against one version land one and refuse the other. It needs `ATOMIC_REQUESTS`. `If-Match: *` matches
  any current version, a list of tags matches if any does, and a `W/` prefix is ignored: the tag is
  the row's version, not one response's bytes, and compression weakens it on the way out. A
  successful write sends the version the database left, read back, and a create sends its new row's.
  `precondition_exempt_actions = {action: reason}` exempts an action; each reason is a
  `NoPrecondition` exemption. Under `IdempotencyMixin` a retry replays its first success instead of
  getting 412, in either order of the two mixins.
- **Five options for it**, each a setting that a view's own attribute overrides:
  `PRECONDITION_IGNORES_WEAK_TAGS` / `precondition_ignores_weak_tags` (default on; off is RFC 9110's
  strong comparison), `PRECONDITION_REQUIRED` (default on; off lets a write without `If-Match` through
  unchecked), `PRECONDITION_ALLOWS_ANY` (default on; off refuses `If-Match: *` with 428),
  `PRECONDITION_MISSING_ROW_STATUS` (404 by default, or the RFC's 412 for a write with `If-Match` to a
  row that isn't there), and `PRECONDITION_NOT_MODIFIED` (default on; off answers `If-None-Match` in
  full). The system check `isik.E003` refuses a value an option can't take, and `isik.W001` warns about
  refusing `*` while not requiring `If-Match`, which protects nothing.
- **Concurrency tokens** (`isik.django.apps.common.db.concurrency`). A model's token is its
  `concurrency_field`: `version` on a `VersionedModel`, else `updated_at` on a
  `DatabaseTimestampsModel`. Any other field is declared with
  `ConcurrencyToken(field, reason=...)`, since a trigger's SQL can't be proven to change it on every
  write. `assert_concurrency_field_changes(instance)` proves it does, on a real database, for a test.
- **`VersionedModel`**: a `version` starting at 1, set to `OLD.version + 1` by a BEFORE UPDATE trigger
  whatever the write set it to. Not editable, and like `updated_at` it doesn't count as a change in
  history.
- **`ConcurrencyTokenField`** (`isik.django.drf.serializers`): the same string as the `ETag`, in the
  body, so each item of a list carries the one to send back.
- **`precondition_coverage()`** (`isik.django.drf.coverage`): which routed writes to one object ask
  for `If-Match`, which are exempt and why, and which don't.
- **System check `isik.E002`**: every routed `PreconditionMixin` view's model has a token that can be
  trusted - not null, an integer, datetime or UUID, kept by one of isik's triggers or declared - and no
  serializer the view declares lets a request write it.
- **`AutoSchema`** documents a `PreconditionMixin` view's `If-Match` / `If-None-Match` headers, its
  `ETag` response header, and its 304, 412 and 428 responses, so generated clients know them.

### Changed

- **`updated_at` now strictly increases on every update.** The trigger stamps
  `GREATEST(clock_timestamp(), OLD.updated_at + interval '1 microsecond')` instead of
  `GREATEST(clock_timestamp(), OLD.updated_at)`. That could leave the value where it was - two writes
  in the same microsecond, or the server's clock stepping back - and then a write made against the old
  value would pass for one made against the new one. Every update now moves it on by at least a
  microsecond, timestamptz's resolution, so `updated_at` is a valid concurrency token on every
  `BaseModel` with no new column. After a clock step back it runs ahead of the clock, a microsecond
  per write, until the clock catches up. **A migration:** every `DatabaseTimestampsModel` - every
  `BaseModel` - gets its trigger replaced on the next `makemigrations`.

## [0.23.0] - 2026-10-15

### Fixed

- **`updated_at` no longer goes backwards.** The `stamp_updated_at` trigger stamped `NOW()`, which in
  Postgres is when the transaction began, not when the row was written. A transaction that began
  first and wrote last - a request under `ATOMIC_REQUESTS`, a long task - stamped the row earlier
  than the write before it, and the history showed that as an `updated_at` pair reading backwards.
  The trigger now stamps `GREATEST(clock_timestamp(), OLD.updated_at)`: the time of the write itself,
  never earlier than the value it replaces. **A migration:** every `DatabaseTimestampsModel` -
  every `BaseModel` - gets its trigger replaced on the next `makemigrations`.

### Changed

- **A save no longer lists a history update just for restamping `updated_at`.** The trigger bumps it
  on every update, so a resource showing `updated_at` listed every save as a change - each sign-in's
  `last_login` write, and a `save()` that changed nothing. A column the row keeps current itself -
  `updated_at` on a `DatabaseTimestampsModel`, any `auto_now` field - no longer decides whether an
  update is listed. It's still shown, and still in `changes` beside a real change; naming it in
  `shows_change_of` makes it count again.
- **`ignores_change_of=` / `HistoryMixin.history_ignores_change_of`** add fields of your own whose
  change alone doesn't list an update. A name that isn't tracked, or that `shows_change_of` also
  names, raises `ImproperlyConfigured`. `history_columns` is now the columns whose change lists an
  update, without the ignored ones.

## [0.22.0] - 2026-10-10

### Fixed

- **A history serializer over a feed of several tracked models no longer raises.** `generic_history_serializer()`
  builds for one model, and a queryset selecting from `pghistory.models.Events` across several hands
  it rows recorded for another. Reading one went straight at `pgh_data[column]`, so the first row
  from a different event model raised `KeyError` and the endpoint answered 500. Such a row now
  renders every one of this model's fields as `null` - all of them, not only the columns it happens
  to lack, because two tracked models usually share `id`, `created_at` and often a `name`, and those
  belong to a different object. The row's own `pgh_model` is what says which model recorded it, so a
  queryset of one concrete event model - which has no such column - reads exactly as before. A row
  recorded for *this* model whose snapshot is missing the column still raises: that is the snapshot
  and the field disagreeing about what is tracked.
- **The generated history serializer can be documented.** It is a plain `Serializer` carrying the
  resource serializer's own fields, and drf-spectacular types a read-only `PrimaryKeyRelatedField`
  from `field.parent.Meta.model`. With no `Meta` it documented every relation in a history as a bare
  string and warned while doing it - isik's own `AutoSchema` failing on isik's own serializer, and a
  project generating with `--fail-on-warn` could not generate at all. The class now carries
  `Meta.model` (the event model), which DRF itself ignores on a plain `Serializer`.


## [0.21.0] - 2026-10-09

### Changed

- **History shows what the resource shows, and nothing else.** `HistoryMixin` served every tracked
  column minus `history_withhold`, with nothing tying that list to the viewset's serializer, so a
  `User` viewset that hid `password` served the hash from `/users/{pk}/history/` the moment someone
  forgot the line. The history now follows the serializer `retrieve` uses: each of its fields that
  renders one tracked column appears under the same name and rendered by the same field, so an entry
  reads like the resource did at that moment. A column the serializer leaves out stays out, `changes`
  included, and an update that changed only such columns isn't listed. Method fields, nested
  serializers, dotted sources and non-primary-key relations are left out - they'd read today's rows.
- `history_shows_change_of = ["password"]` (`shows_change_of=` on `generic_history_serializer()`)
  keeps a hidden field's changes listed as `[None, None]`, as `history_withhold` did - the event says
  the password changed, never the hash. `history_source_serializer()` picks another serializer to
  follow. The history serializer renders with the viewset's context.

### Added

- `HistoryMixin.scope_history(events)` narrows the events both history endpoints return, per
  request - one override for rules about the events themselves, such as only those recorded while
  the caller owned the object (`events.filter(pgh_data__owner_id=request.user.pk)`) or only those
  the caller made. Until now that meant overriding `get_history_queryset()` and
  `get_all_history_queryset()` separately; the hook also covers either override.

### Fixed

- **A template field's loops have one budget per render.** `max_loop_iterations` capped each
  `range()` call on its own, and `max_render_length` only counted output, so three nested
  `range(1000)` loops that wrote nothing ran 300M iterations under `TemplatePolicy.STANDARD()`, and a
  fourth level ran for hours. Every `{% for %}` iteration of a render now counts against
  `max_loop_iterations`, including loops over literals and over the context. Each `range()` call is
  still capped as well.
- **`*` and `**` in a template can't build a huge value.** `{{ "x" * 400000000 }}` allocated 400MB
  before the output check saw it, and `{{ 9 ** (9 ** 9) }}` never finished. A `*` or `**` whose
  result would be longer than `max_render_length` is refused before it's computed.
- **A tag name can't be empty.** `get_tag("")` created a tag named `""`, because the default regex
  ended in `*` and Django skips validators for an empty value. The regex now needs at least one
  character, and `get_tag()` cleans the name through the field, blank check included. The message
  names `.`, which was always allowed, and is translatable.
- **An empty list variable is the empty list.** `comma_separated_list()` read `ALLOWED_HOSTS=` as
  `[""]`, and the int and float lists raised. All three now return `[]` for a value that is set but
  empty. An empty item between two commas is unchanged.
- **A config parse error doesn't print the value.** The `ConfigError` for an unparseable variable
  printed the raw value, so a malformed secret ended up in logs and Sentry. It names the variable and
  the caster (by name, not `<function ... at 0x...>`) instead. The caster's own error is still its
  `__cause__`.

### Removed

- **`UsernameOREmailModelBackend`.** Its `.get(Q(email=x) | Q(username=x))` found two users when one's
  username was another's email, or when two accounts shared an email, and the login was a 500 - so
  one signup could lock someone out of password login. Which lookups are safe depends on what a
  project keeps unique, so isik leaves the backend to the project, or to django-allauth's
  `AuthenticationBackend` (`ACCOUNT_LOGIN_METHODS = {"username", "email"}`). `login_through()` and
  `listed_backend_path()` stay.

### Breaking

- `history_withhold` and `generic_history_serializer(withhold=)` are gone, with no alias: a field
  is withheld by leaving it out of the serializer, and `history_shows_change_of` lists the ones
  whose changes should still show. `generic_history_serializer(model, serializer, ...)` takes the
  resource's serializer. History responses lose every column their serializer doesn't show, use the
  serializer's names and formats (`owner`, not `owner_id`, for a `ModelSerializer`'s foreign key),
  and leave out updates that changed nothing shown.
- `UsernameOREmailModelBackend` is gone, with no alias: a project listing it in
  `AUTHENTICATION_BACKENDS` needs allauth's backend or its own.
- `max_loop_iterations` is a total for the render, not a per-`range()` cap, so a template with two
  loops of 600 now fails under the default 1000. Raise the limit on the policy if one needs more.
- A `*` or `**` in a template whose result would be longer than `max_render_length` raises
  `TemplateSecurityError`, even when the value is never printed (`{% if "x" * 20000 %}`).
- Tag fields get a migration: the default validator's regex and message changed (no SQL).
- `get_tag("")` raises `ValidationError` ("This field cannot be blank.") instead of creating a tag
  named `""`.
- A list caster over a variable that is set but empty returns `[]`: `comma_separated_list()` used
  to give `[""]`, and the int and float lists used to raise, which an `error_default` would have
  caught.
- `ConfigError`'s parse message no longer has the value in it, so code matching on that text needs
  updating.

## [0.20.0] - 2026-10-08

### Fixed

- **isik's own exemptions no longer show up as the project's.** The reasons isik gives for Django's
  validators without a database form (regex, email, URL and the rest) are made from `ready()`, so
  they were recorded at the first frame outside the libraries - `manage.py` - and listed as the
  project's: seven entries under `isik.validators.database-form` on a fresh project, every one at
  `manage.py:15`, and a budget for that rule starting at seven. They are now recorded at the line in
  isik that makes them and left out by default.

### Added

- `@makes_own_exemptions` marks a library function whose exemptions are the library's own. Each is
  recorded at the function's own line with `library=True`. `--include-library` on
  `manage.py exemptions`, and `include_library=True` on `declared_exemptions()`,
  `project_exemptions()` and `project_exemption_rules()`, list them; JSON entries carry `"library"`.
- `lifted_constraint(model, name)`, for a test: lifts one CHECK for a block, from
  `_meta.constraints` and from the table, inside the test's own transaction, and puts it back
  afterwards (`NOT VALID` at the column, so the rows the block wrote stay until the rollback).
- `docs/django/apps/common/db/constraints.md` says what a callable `choices` does: its CHECK is a
  snapshot taken when the app starts. Changing the setting it reads needs a migration, and a test
  that overrides the setting has to lift the constraint.

### Breaking

- `declared_exemptions()` leaves out a library's own exemptions unless `include_library=True`, and
  `assert_exemption_budget()` never counts them. `ExemptionEntry` gains `library`.

## [0.19.0] - 2026-10-08

### Added

- **A validator says whether its rule can hold at the column.** One kept only in `full_clean()` is
  one a `QuerySet.update()`, a `bulk_create`, a data migration or a psql session writes straight
  past, so where the rule is expressible in SQL it now also becomes a `CheckConstraint`. Three
  answers and no fourth: `as_condition` on the class, `@no_database_form(reason)` for a rule no
  column could hold, and `python_only_validator(validator, reason=...)` for one instance that
  declines. See `docs/django/apps/common/db/constraints.md`.
- Translations for Django's `MinLengthValidator`, `MaxLengthValidator`, `MinValueValidator` and
  `MaxValueValidator`, attached to Django's own classes rather than subclassed - so nothing has to be
  imported to get them, and the validators Django builds for itself are answered too. Each returns
  nothing where the column carries the rule already: a `varchar(n)` refuses a longer value by itself,
  and `PositiveIntegerField`'s bounds are the `integer` type plus a CHECK Django writes.
- A field's `choices` becomes a CHECK as well. Django validates them in `full_clean()` and nowhere
  else, so the column took whatever it was handed.
- `isik.E001`, this library's first system check, naming every validator that has said nothing.

### Breaking

- **A hand-written validator that says nothing fails `isik.E001`.** Every project on `BaseModel`
  will name its own validators once, which is the point of the change. Django's auto-added ones are
  not affected - the check reads `_validators`, what a model actually passed.
- **New constraints appear in migrations.** A `makemigrations` after upgrading writes a `CHECK` for
  every `choices` field and for every validator with a database form. Existing rows are checked when
  it applies, so a column holding something outside its own choices will refuse to migrate - which is
  the bug the constraint exists to have caught.
- **A rule enforced at the column can no longer be skipped.** `skip_full_clean()` and
  `SkipFieldValidators` lift a validator; nothing lifts a `CheckConstraint`, and Postgres refuses
  `DEFERRABLE` on one. A rule that has to stay liftable belongs in `python_only_validator`.

## [0.18.0] - 2026-10-08

### Fixed

- django-lifecycle's `bypass_hooks_for(models)` now does something. `FullCleanOnSaveModel.save()`
  replaces `LifecycleModelMixin.save()` rather than extending it, and the bypass is checked inside
  the method that was replaced - so the context manager ran, suppressed nothing, and raised nothing
  to say so. It is now asked about on every save.

### Added

- `bypass_hooks_for` covers deletes as well as saves. `FullCleanOnSaveModel` overrides `delete()` to
  consult it; upstream's `LifecycleModelMixin.delete()` does not, so this goes further than
  django-lifecycle on purpose - the name says hooks, not saves, and a bypass that quietly covers
  half of them is the same trap as one that covers none.

Bypassing hooks still runs `full_clean()`, exactly as `save(_skip_hooks=True)` always has: whether a
row is valid is not a question about hooks, and `SKIP_FULL_CLEAN` remains the only thing that
answers it. Both opt-outs are kept; neither replaces the other.

## [0.17.0] - 2026-10-06

### Added

- `RoutedAction.callback` - the callable the urlconf routes to, so a decorator applied around
  `as_view()` in a urlconf (`csrf_exempt(...)`, `transaction.non_atomic_requests(...)`, a project's
  own marker) can be read off the entry without a second walk of the urlconf.

### Changed

- **Breaking:** `LazyPrimaryKeyRelatedField` takes `queryset_func=` by keyword only, like the rest of
  its options - DRF's related fields never took positional ones.

### Fixed

- `unseen_exemption_calls()` no longer reports the exemption a `@makes_exemption` helper builds
  inside its own body - what a maker makes is recorded at its caller, so that line never appeared
  among the recorded ones and was flagged on every run. Calls inside a maker are skipped; calls to
  it still count.
- `MediaWhiteNoiseMiddleware` takes the script prefix off `MEDIA_URL` only as a whole path segment:
  under a `/sub/` prefix, a `MEDIA_URL` of `/subway/media/` is no longer cut down to `way/media/`.

### Mutation testing

isik is now mutation-tested in full, and every mutant is killed.

- Decorated functions are mutated too: `scripts/mutation_run.py` runs mutmut with a patch
  (`scripts/mutmut_decorators.py`) that emits each mutant copy without the decorators - they stay on
  the dispatching trampoline, so each still runs exactly once - instead of skipping the function. A
  `@makes_exemption` helper keeps its mark on every copy; the exemptions docs show how.
- mutmut 3.8, which recurses into decorated classes.
- No `# pragma: no mutate` remains, and only migrations are left out (`do_not_mutate`). The two
  files that were excluded whole - `metaclasses.py` and `http_exceptions/exceptions.py` - are
  mutated: `HTTPExceptions`' transform hooks are module-level functions now, which mutmut can
  instrument before the class that calls them exists.
- Memoized functions start every test with an empty cache, so a mutant isn't answered from what the
  original computed.

## [0.16.0] - 2026-10-06

### Added

- `makes_exemption(Type)` (`isik.common.utils.exemptions`) - marks a project helper that makes
  exemptions for its caller (`@not_atomic("...")`). Each exemption it makes is recorded where the
  helper was called rather than inside it, and the unseen scan counts calls to it. Under other
  decorators it marks every function down the `__wrapped__` chain.
- `unimported_exemption_types(paths, exclude=TEST_CODE)` - exemption types declared in source whose
  module was never imported, so their rule and exemptions were missing from the listing. Types are
  read with `ast`: a class whose base is `Exemption` or another type (declared in any file, in any
  order), or an `X = exemption_class(...)`. `manage.py exemptions` reports them on stderr, and in JSON
  under `"unimported_types"`.
- `project_urlconfs(urlconf=None)` (`isik.django.apps.common.urlconfs`) - `ROOT_URLCONF`, then every
  host's urlconf when django-hosts is installed and `ROOT_HOSTCONF` is set, each once. Given urlconfs
  (one, or a list or tuple) are used as they are. isik doesn't depend on django-hosts.
- `RoutedAction.urlconf` - the urlconf that routes the entry, since under django-hosts one route can
  appear in several.
- `manage.py exemptions --urlconf` can be given more than once.

### Changed

- `unseen_exemption_calls()` follows `from ... import X as Y`. It also counts calls to types and
  makers that are only declared in the scanned files, not imported.
- `routed_views()`, `routed_actions()`, `request_policy_coverage()`, `idempotency_coverage()` and
  `manage.py exemptions` walk every urlconf the project serves by default (`project_urlconfs()`),
  not only `ROOT_URLCONF`. Without django-hosts that's `ROOT_URLCONF` alone, as before. `urlconf=` also
  takes a list or tuple.
- **Breaking:** `unseen_exemption_calls()` and `unseen_project_exemptions()` skip test code by
  default (`exclude=TEST_CODE`: `tests` directories, `test_*.py`, `*_test.py`, `conftest.py`). Tests
  make exemptions on purpose and never run while a project loads, so every one used to be flagged.
  Pass `exclude=()` to scan everything.
- **Breaking:** `manage.py exemptions --format json` names each `"unseen"` entry's callee `"name"`
  rather than `"type"`, since it can be a maker function as well as a type.

## [0.15.0] - 2026-10-05

### Added

- `Exemption` and `exemption_class()` (`isik.common.utils.exemptions`) - a `str` that skips one named
  rule and carries why, made with `reason=` and held to a floor (40 characters by default, after
  whitespace collapses). A type names its `rule` (a dotted slug, unique across the project) and its
  `why`, which every refusal repeats; `min_length` and `shows_as` (`""` for a `help_text`/`db_comment`
  sentinel) are optional. Equal to and hashed as what it shows as, copied and pickled as itself, and
  written into migrations as the call that made it.
- Listing exemptions by rule: `exemption_types()`, `declared_exemptions(rule=None)` (each records the
  file and line that made it), `assert_exemption_budget(rule, at_most=...)` for a test that makes
  adding one a reviewed change, and `unseen_exemption_calls(paths)` for calls that never ran.
  `manage.py exemptions` (`--rule`, `--rules`, `--format json`) lists a Django project's, with each
  routed `RequestPolicy`'s `{action: reason}` exemptions under `policy.<policy-name>`, and warns
  about exemption calls in the project's own apps that the import didn't run.
- `ViewSetRegistryExemption`, `SerializerRegistryExemption` and `WritesNoGuardedFields` - the types of
  isik's own single opt-outs, under the rules `isik.viewset-registry`, `isik.serializer-registry` and
  `isik.guarded-fields.writes-none`.
- `object_stream_index()` - `track_events()` now gives every event table with a `pgh_obj` a
  `(pgh_obj, -pgh_id)` index, so reading one object's history no longer costs the square of its
  length. `obj_field=None` tables get none; a caller's own `meta["indexes"]` stay beside it.
- `HistoryMixin.history_component_prefix` - goes in front of the generated history serializer's
  name and schema component, so a second `HistoryMixin` viewset over a model (`"Staff"` ->
  `StaffWidgetHistory`) no longer collides with the first. The default `""` changes no name.
- `routed_views()` (`isik.django.drf.coverage`) - every routed view, DRF's or not, each entry's
  `kind` a `ViewKind`: `DRF`, `CLASS` (a Django class-based view, one entry per method it implements)
  or `FUNCTION` (once, `method=None`). `request_policy_coverage(..., plain_views=...)` takes the
  project's own judgment of a view that isn't DRF's - `True`, `False` or a reason - and reports
  those views too. `RoutedAction` gained `kind`, defaulting to `ViewKind.DRF`.

### Changed

- **Breaking - removed, no aliases:** `DeclaredString`, `DeclaredText`, `DeclaredAttribute`, `text()`
  and `attribute()`, and the `isik.common.utils.declared_string` module. Their one use was building
  exemption sentinels, which `Exemption` now does:

  ```python
  # Before
  class NoHelpText(DeclaredString, displays_as=""):
      reason = text(min_length=40)

  help_text=NoHelpText("the labels of its choices already say what it holds")

  # After
  class NoHelpText(Exemption, rule="schema-docs.help-text", why="Every field should say what it holds in help_text.", shows_as=""):
      pass

  help_text=NoHelpText(reason="the labels of its choices already say what it holds")
  ```

  A reason is keyword-only, so a migration that wrote `NoHelpText('...')` needs regenerating (or
  editing to `NoHelpText(reason='...')`).
- **Breaking:** `exempt_from_registry` and `@writes_no_guarded_fields(...)` take a reason of at least
  40 characters, or an instance of their type, and refuse a shorter one when the class is defined.
  The attribute holds the typed exemption afterwards.
- **Breaking:** a `{name: reason}` map (`unguarded_fields`, `<policy>_exempt_actions`,
  `idempotency_exempt_actions`, ...) still has no floor, but refuses a placeholder (`n/a`, `tbd`,
  `none`, `x`, `-`, `.`, `?`) as it does a blank reason.

### Fixed

- `DatabaseTimestampsModel`'s `stamp_updated_at` trigger assigned to `updated_at` by its field name,
  so giving the field a `db_column` failed every UPDATE. It now stamps the quoted column. Every
  project's trigger SQL changes from `NEW.updated_at` to `NEW."updated_at"`, so `makemigrations`
  writes one migration replacing each model's trigger (and adding the new history indexes).

## [0.14.0] - 2026-10-04

### Added

- `Middleware` (`isik.django.apps.common.middleware`) - the `get_response` constructor every
  hand-written middleware opens with, and a `__call__` around `before(request)` (return a response
  to answer without the view) and `after(request, response)`. Django's other hooks stay Django's.
  `RequestContextMiddleware` and `ExceptionHandlerMiddleware` are now built on it.
- `NarrowingFilterMixin` (`isik.django.drf.filters`) - a django-filter filter that leaves the
  queryset alone when its value wasn't given and narrows it with `narrow(qs, value)` when it was, so
  `if value in EMPTY_VALUES: return qs` is written once. isik's own context-field history filter uses it.
- `login_through(request, user, backend)` and `listed_backend_path(backend)`
  (`isik.django.apps.common.backends`) - log in through a backend *class*, resolved to the path it's
  listed under in `AUTHENTICATION_BACKENDS` (a re-exporting package's path counts). An unlisted one
  raises `ImproperlyConfigured` where the login is written, instead of Django's silent logout on the
  next request.
- `Meta.create_only_changes = "refuse"` on `CreateOnlyFieldsMixin` - an update changing a
  create-only field is a 400 naming it (code `create_only`), while the same value sent back
  unchanged still passes. `"ignore"`, the default, keeps today's behavior.
- `SignedInPermission` (`isik.django.drf.permissions`) - refuses anyone not signed in, then asks
  `allows(user, request, view)`. `IsAuthenticatedANDSignupCompleted` is now one.
- `docs/naming.md` - the rules isik's names follow, and `tests/test_naming.py` failing on the parts a
  test can see: American spelling, acronyms in capitals, no truncated class or module names.
- The README and docs index point Django users at the `isik.common.utils` helpers they keep
  rewriting (`first_of`, `not_none`, `with_attrs`, `returns`, `DeclaredString`).

### Changed

- **Breaking - renamed, no aliases:**
  - `DeclaredStr` -> `DeclaredString`, `isik.common.utils.declared_str` ->
    `isik.common.utils.declared_string`.
  - `isik.django.apps.common.fields.gfk` -> `isik.django.apps.common.fields.generic_foreign_key`
    (`AutoGenericForeignKey` is still importable from `isik.django.apps.common.fields`).
  - `AutoGenericForeignKey.limit_gfk_models_to` -> `limit_content_types_to`.
- American spelling throughout: "honors" in the idempotency mixin's misconfiguration message, so its
  catalog entry moved with it.

## [0.13.1] - 2026-10-03

### Fixed

- `isik.__version__` said `0.1.0` in every release since 0.1.0. It is now where the version lives:
  `pyproject.toml` declares the version dynamic and hatchling reads it from `isik/__init__.py`, so the
  two can't disagree.

## [0.13.0] - 2026-10-03

### Added

- `RequestPolicy` + `RequestPoliciesMixin` (`isik.django.drf.viewsets`) - a rule about the request
  ("this organization is set up", "this account has its second factor") on any DRF view, not only one
  with a model surface. `request_policies = [...]` runs after the view's own permissions in
  `check_permissions()`, so a `get_permissions()` override can't drop one. A policy says
  `allows(request, view)`, its `message`/`code`, and can add to its refusal's response (`refused()`,
  for a header DRF can't render). Exemptions are `{action: reason}` under the policy's own attribute
  (`<policy_name>_exempt_actions`, or `exemptions_attribute`).
- `BaseViewSet` - the model-free half of `BaseModelViewSet`: `RequestPoliciesMixin`,
  `ActionSerializerClassMixin` and `GuardedFieldsMixin` on `GenericViewSet`, for a viewset over
  something that isn't one of your models. `BaseModelViewSet` is now built on it.
- `BaseSerializer` - the model-free half of `BaseModelSerializer` (`MetaCombiningMixin`,
  `RequestContextMixin`, `ConditionalSerializerMixin` on `Serializer`). `BaseModelSerializer` is now
  built on it.
- `UUIDPrimaryKeyModel`, `DatabaseTimestampsModel`, `FullCleanOnSaveModel`, `ReprModel`
  (`isik.django.apps.common.db`) - `BaseModel`'s four parts, each usable alone. `BaseModel` is now
  composed from them, with the same fields and behavior.
- `isik.django.drf.coverage`: `routed_actions()` walks a urlconf's DRF views, and
  `request_policy_coverage(policy)` reports each routed action as covered, exempt (with its reason)
  or uncovered - what a project's own check or test fails the build on.
  `idempotency_coverage()` (`isik.django.apps.idempotency.coverage`) does the same for idempotency
  keys.
- `DeclaredStr`, `text()`, `attribute()` (`isik.common.utils.declared_str`) - a `str` sentinel whose
  value, validation (lengths, a pattern) and carried attributes are declared on the class. The first
  `text()` is the positional argument; `displays_as=""` makes it empty to Django while it carries its
  reason. Survives `copy`/`pickle`, and `deconstruct()`s for migrations as itself. isik itself
  doesn't use it - it's for a project's own `Exemption`/`NoComment`/`NoHelpText`.
- Every model field isik declares or generates has a `help_text` (translatable) and a `db_comment`.

### Changed

- **Breaking: an opt-out isik can't check says why.** A reason is any non-blank string; a bare
  `True`, a list of names or a bare decorator raises `ImproperlyConfigured`.
  - `exempt_from_registry = "<why>"` on viewsets and serializers.
  - `unguarded_fields = {field: reason}` and `actions_writing_no_guarded_fields = {action: reason}`.
  - `@writes_no_guarded_fields("<why>")`.
- **Breaking: migrations regenerated.** The idempotency apps' `0001_initial` now carries every
  column's comment - regenerated in place rather than followed by a `0002`, so a project that
  migrated 0.12.0 gets no comments until it recreates those tables. Models built by isik's makers
  (`votes()`, `notes()`, `comments()`, `bookmarks()`, `tags()`) and `AutoGenericForeignKey`'s columns
  now carry `help_text`/`db_comment`, so `makemigrations` will want an `AlterField` for each.
- `BaseModelViewSet`'s mixin order: the model-free ones now come after the model-bound ones, as
  `BaseViewSet`.

### Fixed

- `HistoryContextTask` put the cause's raw values in the message headers, and a `UUID` user pk -
  pghistory's own value on any project with UUID primary keys - can't be encoded by AMQP:
  `FrameSyntaxError` on every task dispatched from an authenticated request, with the default
  settings, on RabbitMQ. The cause now travels through `header_safe()`: the JSON encoder pghistory
  stores its context with, so a value becomes what its row would hold anyway. Override
  `header_safe()` for values that encoder doesn't know.

## [0.12.0] - 2026-10-02

### Added

- Idempotency keys (`isik.django.apps.idempotency`). A caller sends `Idempotency-Key: <uuid>`, and a
  retry of the same request gets the first response back instead of the work being done twice.
  `IdempotencyMixin` (`isik.django.apps.idempotency.drf`) honors it on any DRF view. The claim is
  inserted inside the request's transaction, against a `UNIQUE (claimed_by, key)` index, so a
  concurrent retry waits for the first request and then replays it, or runs for real if it rolled
  back. There is no in-flight state, nothing to reap and no expiry. Needs `ATOMIC_REQUESTS` (or an
  equivalent transaction) and Postgres.
  - Two claim apps, install one: `idempotency.by_reference` (`IdempotencyClaim`) replays by
    re-serializing the row the response named and never stores a body;
    `idempotency.with_body` (`IdempotencyClaimWithBody`) keeps the body, through a pluggable codec
    (`IDEMPOTENCY_BODY_CODEC`) so it can be encrypted at rest. Each ships its own migration, so the
    body column only exists where it's used. Or subclass `AbstractBaseIdempotencyClaim` /
    `AbstractIdempotencyClaim` / `AbstractIdempotencyClaimWithBody` and set `IDEMPOTENCY_CLAIM_MODEL`.
  - Covers `POST` by default, with the key required. `{action: reason}` exemptions
    (`idempotency_exempt_actions`), and `idempotency_no_replay_actions` for responses shown once:
    those keep only their status and refuse a repeat with 409.
  - The fingerprint is sha256 over method, path, sorted query and the body as sorted-key JSON, so
    reordered JSON is the same request. An uploaded file is described by its content hash rather than
    the multipart bytes, whose boundary changes on every retry. What the body is compared by can be
    replaced globally (`IDEMPOTENCY_NORMALIZE`), per view or per `@action`.
  - Answers: 400 for a missing or malformed key, 422 for a key reused on a different request, 409 for
    a no-replay action, 410 for a replay whose row is gone, `Idempotent-Replayed: true` on a replay.
  - A raised failure rolls its claim back. A returned 4xx releases its claim. Either way the key isn't
    spent.
  - `IDEMPOTENCY_LOCK_TIMEOUT` (milliseconds, off by default) bounds how long a retry waits on the
    first request, answering 409 `idempotency_key_in_flight` when it runs out.

## [0.11.0] - 2026-09-27

### Added

- `HistoryContextMiddleware` (`isik.django.apps.common.middleware`) - pghistory's `HistoryMiddleware`,
  plus `open_history_context()` (`isik.django.apps.common.db`) to read the context it opened while
  the request is served. pghistory publishes no reader of its own. It reads the live context, so a
  user DRF authenticates in the view is included, which a copy taken in `get_context()` would miss.
- `HistoryContextTask` (`isik.django.celery`, new `celery` extra) - a Celery task base whose history
  rows name whoever caused the task. The request's cause travels in the message headers and is
  re-opened around the task body in the worker, with the task's name added. `carried_history_keys`
  picks which keys travel (`user` by default, never the `url`). A task nobody asked for records
  `caused_by: "system"` rather than an empty context. A caller's own headers are kept. A task run
  inside a request (eagerly, or called directly) leaves that request's context untouched.

## [0.10.0] - 2026-09-25

### Added

- `django_permission(permission, message=None, name=None)` (`isik.django.drf.permissions`) - a
  permission that passes only if the caller holds a Django permission (`request.user.has_perm`). Takes
  a permission name, a `str` subclass, a StrEnum/TextChoices member, or an Enum member whose value is
  one, and passes it to the backends untouched. Request-level only: `ModelBackend` answers `False` to
  every object-level check. An unauthenticated request is refused without asking the backend. Named
  after the permission (`HasInvitationsIssuePublicInvitation`). `message=` takes a template with an
  optional `%(permission)s` placeholder, a fixed message, or a callable asked on refusal as
  `message(permission=, request=, view=)`. By default it names the permission.
- Every user-facing string isik produces is translatable - permission messages, validation errors,
  HTTP exception descriptions (including stdlib's `HTTPStatus` ones in the middleware's response), and
  every raised exception, configuration errors included. With Django they come from Django's own
  catalogs. Without Django, from stdlib gettext's `isik` domain. Errors raised at import time fall back
  to the untranslated text instead of failing with `AppRegistryNotReady`. `isik/locale/isik.pot` lists
  every message for `msgmerge`. See `docs/translations.md`.

### Changed

- The `drf` extra now brings the `django` extra with it. `isik.django.drf` builds on `isik.django.apps`
  (`BaseModel`, history tracking), so `pip install isik[drf]` on its own used to leave imports failing.
- `README.md` is its own page instead of a symlink to `docs/INDEX.md`, whose `docs/`-relative links
  broke from the repo root on GitHub and on PyPI. It links to the docs with absolute URLs.

### Fixed

- `prevent_actions`, `only_actions`, `user_property` and `object_property` built their messages with
  an f-string inside `gettext_lazy`, so the msgid changed with every value and could never be
  translated. They use placeholders now; the rendered English is unchanged.
- `SkippableValidatorsMixin` (and so every `BaseModel`) connected one `class_prepared` receiver per model
  class with `sender=cls`. Django keys those by `id(cls)` and never removes them, so once a model class
  was freed (one defined in a test, or under `isolate_apps`), the next class allocated at the same
  address inherited the receiver and had its validators wrapped without mixing it in - an intermittent
  failure, and one leaked receiver per model. It's now a single receiver that checks what it's handed.
- `BaseModel`'s `id`/`created_at`/`updated_at` `verbose_name`s were translated once, at import, in the
  default language. They're lazy now, so they follow the active language. No migration.

## [0.9.0] - 2026-09-25

### Changed

- **Breaking:** `guarding()`'s value-targeted form is now its own keyword, `setting=`:
  `guarding(is_owner("issued_by"), setting={"names_issuer": True})`. `fields=` takes field names only,
  and a dict passed to it raises `ValueError` pointing at `setting=`. As `fields={...}`, it read as
  "names_issuer: guarded, yes" rather than "guarded when set to True".
- `is_owner(owner_field, of=None)` - both halves take a dotted path or a callable, so an owner can be
  relations away (`is_owner("installation.organization")`) or computed (`is_owner(lambda obj: ...)`).
  A path broken by a missing attribute or a `None` relation means "not the owner". A dotted
  `owner_field` used to be read as one attribute name and so always refused.
- `user_property`/`object_property` take the model's own descriptor, or a name, as the first
  argument: `user_property(User.is_staff)`, `user_property(User.quota)`, `user_property("is_app")`.
  Properties, model fields, forward and reverse relations, and both `functools`' and Django's
  `cached_property` all resolve to the attribute they read, which is then read off the instance, so
  a `cached_property` keeps its cache (a `property_=` used to be called through its raw `fget`). A
  reverse relation resolves to its accessor, not to the field on the other model. Anything with no
  name to find, like a plain class attribute's value, raises `TypeError`. `property_=`/`attribute=`
  still work.
- **Breaking:** generated permission classes are named like classes, not like the call that made
  them: `is_owner("issued_by")` is `IsOwnerByIssuedBy` (was `IsOwnerPermission(owner_field=issued_by)`),
  `is_owner("tenant", of="organization")` is `IsOwnerByTenantOfOrganization`, `user_property("is_verified")`
  is `UserIsVerified`, `object_property("is_app")` is `ObjectIsApp`, `prevent_actions("create", "destroy")`
  is `PreventCreateAndDestroy`, and `guarding(~object_property("is_app"), actions=["destroy"])` is
  `NotObjectIsAppForDestroy` (compositions are named too - `AOrB`, `AAndB`, `NotA` - where they used
  to show up as `SingleOperandHolder`). Nothing reads these names but people and error messages.

### Fixed

- A field guard no longer raises `ImproperlyConfigured` (a 500) when the request can't write the
  guarded field. That happened when `?only=`/`?exclude=` dropped it (a client could trigger it) or when
  the action's serializer from `serializer_class_action_map` doesn't carry it. Such a field is skipped
  now. A name that none of the viewset's serializers has still raises, as a typo.

### Added

- `name=` on every factory that builds a class for its caller: `is_owner`, `user_property`,
  `object_property`, `prevent_actions`, `guarding`, `generic_vote_serializer`/`generic_comment_serializer`/
  `generic_note_serializer`/`generic_bookmark_serializer`, `generic_tag_serializer`,
  `generic_history_serializer` and `FakeErrorSerializer`. Always optional; the defaults are unchanged
  apart from the permission names above.
- `model_name=` on `votes()`/`comments()`/`notes()`/`bookmarks()`, and `tag_model_name=`/
  `through_model_name=` on `tags()`, to name the generated models. Defaults unchanged, so existing
  tables and migrations are untouched.
- `guarding.values(*values)` - a `setting=` target matching any of several values:
  `setting={"status": guarding.values(Status.APPROVED, Status.FEATURED)}`. Every target is normalized
  to a `GuardTarget` when the guard is built (`ANY_VALUE` for `fields=`, `EqualsTarget` for a plain
  value, `OneOfTarget` for `guarding.values`); subclass `GuardTarget` for a custom one.
- Public building blocks, usable on their own: `guarding_values` (what `guarding.values` is),
  `GuardTarget`/`EqualsTarget`/`OneOfTarget`/`AnyValueTarget`, `evaluate_permission` (a permission
  tree as one predicate, three-valued without an object), `descriptor_attribute_name`, and
  `permission_name` (a class-style name for any permission entry, compositions included).
- Field guards can't be skipped by overriding a handler. `FieldGuardsOnSaveMixin` (part of
  `BaseModelSerializer`) runs the current viewset's field guards inside `save()`, before the write,
  however the serializer was built, and counts `save(**kwargs)` values as part of the write. Any
  other unsafe request that succeeds without its guards having run (a plain serializer saved by
  hand, an ORM write in a custom action) raises `ImproperlyConfigured` inside `transaction.atomic()`
  on every database (`field_guard_databases` narrows it), so its database writes roll back.
  `@writes_no_guarded_fields` marks an action that writes no guarded field. `destroy` is exempt via
  `actions_writing_no_guarded_fields`. A request DRF answers from an exception (a refused guard, a
  failed validation) rolls back whatever the handler wrote before it, `on_commit` callbacks
  included. The save hook only checks serializers for the viewset's own model.
  `check_guarded_fields()` now also takes `save_kwargs` and checks `many=True` writes row by row.
- `only_actions(*actions, name=None)` - the complement of `prevent_actions`: allows only the given
  actions (`OnlyListAndRetrieve`). Refuses to be built with none.
- `guarding.other_than(*values)` and `guarding.matching(predicate)` - `setting=` targets for "anything
  but these" and "whatever this callable accepts" (`NotOneOfTarget`/`MatchingTarget`, also public as
  `guarding_other_than`/`guarding_matching`).
- Shared-serializer check: when two `GuardedFieldsMixin` viewsets share a serializer and only one guards
  a field, defining the second raises `ImproperlyConfigured` naming both. A viewset that leaves the
  field open on purpose lists it in the new `unguarded_fields` attribute.
- `words_to_pascal(text)` (`isik.common.utils`) - PascalCase from any run of words, splitting on every
  non-alphanumeric character and keeping inner capitals, so already-PascalCase names survive
  (`snake_to_pascal("IsSuperUser")` gives `"Issuperuser"`).

## [0.8.0] - 2026-09-25

### Added

- `guarding(predicate, fields=... | actions=..., message=None)` (`isik.django.drf.permissions`) - narrows
  any permission, `&`/`|`/`~` compositions included, to some actions or some fields. `actions=` refuses
  with a 403 where DRF runs permissions. `fields=` refuses a write that actually changes a guarded field
  with a `ValidationError` keyed by that field, checked after validation against the typed value
  (a field echoed back unchanged isn't a change). `fields=` also takes a dict of target values, to
  guard only one direction of a toggle. The predicate is evaluated as one expression over request and
  object, so `~` works on object-level permissions (it refuses everything under DRF's own `NOT`).
  Without an object, object-only parts are unknown and an unknown answer allows. A guard must be a
  top-level `permission_classes` entry: composing one raises `TypeError`/`ImproperlyConfigured`,
  and a `fields=` guard on a viewset that doesn't run field guards raises `ImproperlyConfigured` rather
  than silently permitting everything.
- `GuardedFieldsMixin` (`isik.django.drf.viewsets`) - runs `fields=` guards from `perform_create`/
  `perform_update`, or explicitly via `check_guarded_fields(serializer)`. Composed into `BaseModelViewSet`.
- `object_property(property_=None, attribute=None)` - the `user_property` counterpart for the object
  being acted on, e.g. `guarding(~object_property(attribute="is_app"), actions=["partial_update"])`.
- `is_owner(owner_field, of=None)` - `of` compares `obj.<owner_field>` to an attribute of the user
  (dotted paths allowed) instead of the user itself, for rows owned by a tenant rather than a person.
  The generated class name only changes when `of` is given.

## [0.7.0] - 2026-09-10

### Added

- `DeclaredOrderingMixin`/`DeclaredOrderingFilter` (`isik.django.drf.viewsets.ordering`) - `declared_ordering`
  maps a `?ordering=` key exposed to API clients to the real field(s) (or ordering expression) it
  orders by, for a value that isn't itself a field - a stand-in for several columns, or one that
  shouldn't leak the real column name. Mirrors `FilterSetMixin`'s `declared_filters`: a key's `-`
  counterpart is always valid too and flips the sign of every field it maps to, and
  `DeclaredOrderingFilter` must be present in `filter_backends` (a drop-in `OrderingFilter`
  replacement) or this fails loudly at class-definition time. Composed into `BaseModelViewSet`
  alongside `ReverseOrderingMixin`.

## [0.6.0] - 2026-08-30

### Added

- `validate_inputs(*validators, **kwarg_validators)` (`isik.common.utils`) - decorator validating a
  function's own arguments where the function is declared, before its body runs. Positional
  validators line up with the function's positional parameters left to right (`self`/`cls` skipped
  by name); keyword validators name a parameter directly. A validator is any callable: return falsy
  to fail with a plain `ValueError` naming the argument and its value, or raise your own exception
  to propagate it unchanged instead - no single validator "protocol" required.

## [0.5.5] - 2026-08-30

### Fixed

- `isik.django.drf.spectacular.AutoSchema` no longer advertises the tracked model's own
  `filter_backends`-derived filters (e.g. `is_active`, `created_at__gte`) on `HistoryMixin`'s
  `history()`/`history_list()` routes - passing them there did nothing, since neither action calls
  `filter_queryset()`.
- `include=` is now omitted entirely from a `ConditionalSerializerMixin` serializer's documented
  parameters when it declares no `Meta.relational_fields`, instead of being published with no enum
  (effectively free-text, accepting a value that does nothing).
- A view whose `get_serializer_class()` raises (e.g. `GenericAPIView`'s own default, when
  `serializer_class` was never set) no longer fails `AutoSchema`'s entire document - caught the same
  way drf-spectacular's own equivalent internal call already is.

## [0.5.4] - 2026-08-30

### Added

- `drf-spectacular` is now part of the `drf` extra (`isik[drf]`) - `isik.django.drf.spectacular.AutoSchema`
  wires it project-wide, fixing schema gaps that are properties of isik's own mixins:
  - `HistoryMixin`'s `history()`/`history_list()` are now typed as returning a paginated array, get
    distinct operation ids instead of colliding (they tokenize identically once the path parameter
    is dropped), and their built-in filters appear as query parameters (`history_filterset_class`
    is applied inside the action rather than exposed as `filterset_class`, so drf-spectacular's own
    introspection never saw it otherwise).
  - Any serializer using `ConditionalSerializerMixin` gets `only=`/`exclude=`/`include=` documented
    as query parameters - read straight off the query string, so there was nothing for schema
    introspection to find on its own before. `include=`'s enum comes from `Meta.relational_fields`.

## [0.5.3] - 2026-08-30

### Added

- `context_field_filter(event_model, name)` (`isik.django.drf.viewsets`) - filters `HistoryMixin`'s
  history endpoints on a `ContextField`'s own real, indexed column instead of a `pgh_context` JSON
  lookup (`context_filter()`). `HistoryMixin`'s built-in `actor` filter uses it automatically
  whenever the tracked model has an `actor` `ContextField`, and unlike the JSON-based fallback,
  needs no `pghistory.middleware.HistoryMiddleware` installed.

### Fixed

- `HistoryMixin.check_permissions()` now enforces `history_list_permission_classes` directly
  (moved off `get_permissions()`, which a subclass is far more likely to override wholesale for
  unrelated reasons and silently drop the check by doing so).
- `HistoryMixin.history()`'s docstring no longer leaks its own implementation rationale into the
  public API description a schema generator publishes - trimmed to the one sentence a caller needs.

## [0.5.2] - 2026-08-30

### Added

- `generic_history_serializer(model, withhold=[...])` (`isik.django.drf.serializers`) - keeps a
  named tracked field out of the flattened output entirely, while `changes` still records that it
  changed at that event with its `[old, new]` pair nulled instead of the field's real values.
  Different from `track_events(exclude=[...])`, which drops a field from the event table itself -
  this is about API exposure, not retention. Explicit, one field name at a time; isik never
  guesses at what "looks sensitive". `HistoryMixin.history_withhold` forwards into it.
- `HistoryMixin.history_list_scoped_to_queryset` (`isik.django.drf.viewsets`, default `False`) -
  restricts `GET <endpoint>/history/` to events for objects `self.get_queryset()` would return,
  for a viewset whose `get_queryset()` is itself a security boundary rather than a convenience.

### Fixed

- `HistoryMixin.history()` hardcoded a `pk=None` parameter, so a viewset with a custom
  `lookup_field` (e.g. `lookup_field = "schema_name"`) raised `TypeError` before reaching a line
  of it - a 500, not a 4xx. Now takes `*args, **kwargs` like any other DRF detail action.
  `history()`/`history_list()` also gained their own docstrings, instead of falling back to the
  viewset's when a schema generator asks for one.
- `HistoryMixin`'s auto-built `FilterSet` silently ignored a value that failed a declared filter's
  own validation (e.g. `?created_after=not-a-date`, or `?actor=<uuid>` against the built-in
  integer-typed filter) and just answered as if unfiltered - django-filter's own default behavior.
  It now raises a 400 naming the rejected value instead. `context_filter()`'s own docstring points
  at `filter_cls=` for a project whose actor pks aren't integers, rather than isik guessing a type.

## [0.5.1] - 2026-08-30

### Fixed

- A `ContextField` named `"actor"` (`isik.django.apps.common.db`) - a `ForeignKey` one, producing
  a real `actor_id` column - collided with `generic_history_serializer()`'s own reserved
  `actor_id` name and raised `ImproperlyConfigured`, with no way to resolve it (`track_events(
  exclude=[...])` only excludes tracked *model* fields, not context fields). The real column now
  wins instead: `generic_history_serializer()`/`HistoryMixin` serialize `actor_id` from it,
  typed and indexed, and skip the `pgh_context` JSON annotation they'd otherwise fall back to.
- `generic_history_serializer()`'s `changes` (`isik.django.drf.serializers`) could include a
  `ContextField` column (e.g. `actor_id`) as though it were a change to the tracked object -
  pghistory diffs every non-`pgh_`-prefixed column on the event row generically, so a handoff
  between two actors with no real field edit reported `{"actor_id": [alice.pk, bob.pk]}`. Context
  field keys are now filtered out of `changes` - they record who acted, not what changed.

## [0.5.0] - 2026-08-29

### Added

- `ContextField`/`track_events(context_fields=[...])` (`isik.django.apps.common.db`) - real,
  indexed columns on a `@track_events()` event model, stamped from `pghistory.context()`/
  `HistoryMiddleware`'s own request-scoped context via one combined `BEFORE INSERT` trigger,
  instead of a `pgh_context__<key>` JSON lookup done at query time. Composes with
  `track_events(meta={"indexes": [...]})` for a composite index across multiple context fields -
  nothing isik-specific, `meta=` and `context_fields=` both just feed the same
  `pghistory.track()`/`create_event_model()` call.

### Changed

- `BaseModel.created_at`/`updated_at` (`isik.django.apps.common.db`) are now maintained at the
  database level instead of Django's `auto_now_add`/`auto_now`, which only fire from
  `Model.save()` and left `updated_at` silently stale after `QuerySet.update()`/`bulk_update()`/
  raw SQL. `created_at` gets `db_default=Now()` plus a trigger refusing any UPDATE that changes
  it; `updated_at` is stamped by a `BEFORE UPDATE` trigger on every UPDATE regardless of how it
  was issued. **Breaking**: requires `pgtrigger` in `INSTALLED_APPS` (already installs as
  `django-pghistory`'s dependency) - `BaseModel` raises `ImproperlyConfigured` at import time if
  it's missing. No migration path is provided for existing rows; a project adopting this takes
  its own migration.

## [0.4.1] - 2026-08-10

### Fixed

- `context_filter()`'s default filter (`isik.django.drf.viewsets`): `NumberFilter` cleans into a
  `Decimal`, which psycopg's JSON parameter adapter can't serialize when comparing against a
  pghistory context key transform - now defaults to an `IntegerField`-based filter instead.

### Changed

- Removed dead code exposed by mutation testing: `orm.starts_with()`'s redundant `output_field`
  (`Case` already infers it), `AutoGenericForeignKey`'s no-op `self.name = name` and `db_index=True`
  kwarg (both always overwritten/defaulted downstream), `CreateOnlyFieldsMixin`'s no-op
  `required=False` (DRF's own `include_extra_kwargs()` strips it once `read_only` is set), and the
  `target_name`/`target_related_name` defaults duplicated on `tags()`/`notes()`/`votes()`/
  `bookmarks()`/`comments()`'s internal `_XxxField.__init__` classes (now required kwargs, since
  their public makers always forward explicit values).
- Closed out the mutation-testing gate added in 0.4.0 from 654 surviving mutants to zero: real
  tests added wherever a mutation was actually observable (field-forwarding methods on the
  votes/bookmarks/notes/comments mixins, unique-constraint/constraint-name correctness asserted
  against live model meta instead of pre-migrated DB schema, exact error-message assertions,
  kwargs-forwarding), everything else marked `# pragma: no mutate` only once proven equivalent.

## [0.4.0] - 2026-08-10

### Added

- `event_model_for`/`history_middleware_installed` (`isik.django.apps.common.db`) - resolve the
  Event model django-pghistory generated for a `@track_events()`-tracked model, and detect
  whether `pghistory.middleware.HistoryMiddleware` is installed.
- `generic_history_serializer` (`isik.django.drf.serializers`) - a read-only serializer over a
  `@track_events()`-tracked model's history: `event_id`/`event_created_at`/`action`, a SQL-computed
  `changes` diff against the previous event of the same object, and every tracked field flattened
  at the top level, typed to match the real model field.
- `HistoryMixin`/`context_filter` (`isik.django.drf.viewsets`) - adds two paginated actions to a
  `BaseModelViewSet` for a `@track_events()`-tracked model: `GET <endpoint>/{pk}/history/` (one
  object, governed by the viewset's own permissions) and `GET <endpoint>/history/` (every
  instance, restricted to superusers via `history_list_permission_classes`). Both filterable on
  `action`/`created_after`/`created_before`/`object_id`/`actor` out of the box and extensible via
  `extra_history_filters`.
- Mutation testing via `mutmut` across `isik/`, run in CI (`.github/workflows/mutation.yml`) on
  every push/PR to `master` and gated on zero surviving mutants; genuinely equivalent mutants are
  marked `# pragma: no mutate` instead of chased with a test.

### Fixed

- `FlattenedOneToOneMixin`: a Django `ValidationError` raised by a model-level validator/`clean()`
  on the related object (only reachable via `full_clean()` inside its own `save()`, invisible to
  DRF's automatic per-field validation) is now translated into a DRF `ValidationError` via
  `django_to_drf_validation_error`, instead of surfacing as an unhandled 500.
- `ViewSetRegistryMixin`/`ModelSerializerRegistryMixin`: a class redefining itself under the same
  `__module__`/`__qualname__` (e.g. the same test rerunning in one process, or dev-server
  autoreload) no longer raises `ImproperlyConfigured` - only a genuinely different class claiming
  an already-registered model is treated as a conflict.

## [0.3.0] - 2026-08-03

### Added

- `config.ref()` (and `ref()`/`Ref` in `isik.common.config`) lets a caster's
  `missing_default` or `error_default` fall back to another setting in the same schema -
  e.g. `config.ref("PAGE_SIZE")` or `config.ref(dot="DRF.PAGE_SIZE")` - instead of only a
  static value. Referenced settings are resolved through their own caster/environment
  variable and can chain through further refs; unknown targets, nested-config targets, and
  ref cycles raise `ConfigError`.
- `is_base_class = True` on `RequiredAttributesMixin`, `ViewSetRegistryMixin`, and
  `ModelSerializerRegistryMixin` marks a class as a new base rather than a leaf: it's
  exempted from the required-attributes check without redeclaring `required_attributes`,
  and the two registry mixins fork a private `model_map` for that branch - so a project can
  build several independent `BaseModelViewSet`/`BaseModelSerializer` hierarchies (e.g. one
  per API) without them fighting over one global registry.
- `WriteOnlyFieldsMixin` (`isik.django.drf.serializers`) - `Meta.write_only_fields` marks
  fields settable but never serialized, the `create_only_fields` counterpart for secrets.
  Composed into `BaseModelSerializer`. A field in both `write_only_fields` and
  `create_only_fields` raises `ImproperlyConfigured` at class-definition time instead of an
  opaque assertion error on the first update request.
- `none_during_schema_generation` (`isik.django.drf.viewsets`) - decorator for a
  `get_queryset()` override that returns `self.model.objects.none()` during
  drf-spectacular/drf-yasg schema generation instead of running against
  `self.request.user` (which is `AnonymousUser` at that point).
- `FlattenedOneToOneMixin` (`isik.django.drf.serializers`) - `Meta.flattened_one_to_one_fields`
  exposes a reverse one-to-one relation's fields as if they were declared directly on the
  parent serializer, read and write-through (creates the related row on write if missing,
  updates it in place otherwise, both in one atomic transaction with the parent). Composed
  into `BaseModelSerializer`.
- Documentation across the DRF, feedback, tags, and templated_fields modules, plus a note on
  `BaseModel` about a `django_lifecycle`/`classproperty` interaction that can cause infinite
  recursion.

### Fixed

- `isik.django.drf.pagination.PageNumberPagination` now caps `page_size` at 1000 by
  default, overridable via a `DRF_PAGINATION_MAX_PAGE_SIZE` Django setting or by setting
  `max_page_size` on a subclass - previously a client could request an unbounded page size.
- `ContextLocal._get_var`: lock the create-if-missing branch, closing a race where
  concurrent first access to the same key could orphan a `ContextVar`.
- `user_property`: deny instead of crashing when `request.user` lacks the checked
  attribute/property (e.g. `AnonymousUser`).
- `UsernameOREmailModelBackend`: return `None` instead of crashing with
  `MultipleObjectsReturned` on an empty/`None` username.
- `serializer_method_include`: pass `None` through instead of crashing on `_path_override`
  when the wrapped getter returns a nullable relation.
- `BaseModel`: snapshot field values before lifecycle hooks run and widen `update_fields`
  with anything a hook (or `full_clean`) mutates, so hook-driven changes to fields outside
  `update()`'s own kwargs are no longer silently dropped from the `UPDATE`.
- `FakeErrorSerializer`: resolve fields by instantiating the source serializer instead of
  reading `Meta.fields` directly - now works with `Meta.exclude`, `Meta.fields = "__all__"`,
  and plain serializers with no `Meta` at all.
- `FilterSetMixin.filterset_class`: cache the built class per subclass instead of rebuilding
  it on every access.
- `purge_iterable`: build the exclusion set once instead of once per iteration.
- `enabled_if`: wrap the original function with `@wraps` in the disabled branch instead of
  returning a placeholder disconnected from it entirely.
- `CookieORHeaderSessionMiddleware`: raise `ImproperlyConfigured` at middleware init if
  `SESSION_HEADER_NAME` is missing, instead of crashing on request.
- `IsAuthenticatedANDSignupCompleted`: raise `ImproperlyConfigured` instead of a bare
  `AttributeError` when the user model never defines `SIGNUP_COMPLETED_FIELD`.

## [0.2.0] - 2026-07-24

### Added

- `feedback` app: `votes()`/`bookmarks()`/`notes()`/`comments()` model makers attach a
  per-host interaction model via `contribute_to_class()`, no migration to hand-write; each
  ships a `UserXMixin` (`user.upvote(post)`, `user.add_note(post, "...")`) and a
  `generic_x_serializer()`/`generic_x_field()` DRF helper.
- `tags` app: `tags()` attaches a per-host `Tag` pool plus an M2M through-table, deduped by
  name; `add_tag()`/`remove_tag()`/`set_tags()`/`tag_names()`, a
  `generic_tag_field()`/`generic_tag_serializer()` DRF pair, and name validators enforced
  through the shared `get_tag()` choke point so no write path can slip an invalid name
  through.
- `templated_fields` app: `TemplateCharField`/`TemplateTextField` store a Jinja template
  rendered on demand against a caller-supplied context; sandboxed via Jinja's
  `SandboxedEnvironment` plus an AST-based `TemplatePolicy` allowlist
  (loops/conditionals/macros/filters/tests) with resource limits; DRF integration renders
  `{"raw", "rendered"}` automatically and adds a live-preview viewset action.
- `isik.django.drf` gains `serializers/`, `viewsets/`, `utils/` packages and `schema.py`:
  model/viewset registries, conditional include/only/exclude, create-only fields, a
  Meta-combining serializer mixin, current-user default, lazy relations, a related-count
  field, and filterset/ordering/protected-destroy viewset mixins.

### Changed

- `common` app restructured into `admin/`, `db/`, `email/`, `skippable_validators/`
  packages, plus shared `_model_makers.py` plumbing used by both `feedback` and `tags`.

### Fixed

- `parse_and_check()` only catches exceptions prosemirror-py actually raises
  (`ValueError`/`AssertionError`), not Django's `ValidationError`.

## [0.1.0] - 2026-07-12

Initial release: `isik`, a personal toolkit of everyday Python/Django/DRF utilities.

### Added

- `isik.common.utils`: `noop`, `identity`, `with_attrs`, `returns`, `raises`,
  `camel_to_snake`, `snake_to_pascal`, `snake_to_human`, `require_exclusive_keys`,
  `not_none`, `first_of`, `cloned`, `Sentinel`, `purge_iterable`, `purge_mapping`,
  `all_combinations`, `TransformExceptions`, `SuppressAndRun`, `suppress_callable`,
  `ThreadLocal`, `ThreadLock`, `ContextLocal`, `get_cached`, `enabled_if`.
- `isik.django.apps.common`: `BaseAdmin` (DALF + django-object-actions base admin) with an
  `action()` decorator; `UsernameOREmailModelBackend` auth backend; `AutoGenericForeignKey`;
  `MediaWhiteNoiseMiddleware`; `CookieORHeaderSessionMiddleware`; `BaseModel` (skippable
  validators + django-lifecycle base model); `starts_with()`/`get_object_or_none()` ORM
  helpers; `track_events()` for django-pghistory; `mjml_template()`/`text_template()` email
  renderers; `AllowedCharactersValidator`; skippable validators
  (`make_skippable`, `SkipFieldValidators`, `SkipNamedValidators`,
  `SkippableValidatorsMixin`).
- `isik.django.drf`: `make_filters()`; `PageNumberPagination`; permissions (`ReadOnly`,
  `IsAnonymous`, `IsSuperUser`, `IsAuthenticatedANDSignupCompleted`, `is_owner()`,
  `prevent_actions()`, `user_property()`).
- `isik.sentry.utils`.
- `django_to_drf_validation_error`, a utility turning Django validation errors into DRF
  validation errors.

### Changed

- `exceptions.py` renamed to `error_handling.py`; `TransformExceptions` now supports
  two-step building - skip passing `transform` and instead decorate a named function later,
  useful when the transform is more than a one-liner.

### Fixed

- Generic foreign key resolution now finds models from strings properly.
- `MediaWhiteNoise` internal methods updated to match the latest Whitenoise version.
- Skippable validators now use the class-prepared signal to set up the skippable feature,
  compatible with Django's metaclasses.
