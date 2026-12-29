# checks

isik's own system checks. Each is on by default, and each is tuned or turned off in `ISIK["DJANGO"]["CHECKS"]`,
named by enums rather than strings - `Check`, `CheckOption` and `Severity`, all from
`isik.django.apps.common.checks`:

```python
from isik.django.apps.common.checks import Check, CheckOption, Severity

ISIK = {
    "DJANGO": {
        "CHECKS": {
            Check.DOCUMENTATION: {CheckOption.APPS: ["billing", "accounts"]},
            Check.IDEMPOTENCY: {CheckOption.URLCONFS: ["config.urls.api"]},
            Check.NOT_ATOMIC: {CheckOption.SEVERITY: Severity.WARNING},
            Check.HISTORY_INDEXES: {CheckOption.ENABLED: False},
        },
    },
}
```

They're plain `Enum`s, not `StrEnum`s, so a string never stands in for one: `"idempotency"` as a key, or
`"warning"` as a severity, is an error (`isik.E012`) naming the member to write instead. The module
imports nothing of a project's, so a settings file can import it.

| Check | Id | Refuses |
|---|---|---|
| `Check.VALIDATORS` | `isik.E001` | a validator that doesn't say whether it holds at the column ([constraints](db/constraints.md)) |
| `Check.CONCURRENCY_TOKENS` | `isik.E002` | a precondition view comparing a token a write can keep ([preconditions](../../drf/viewsets/preconditions.md)) |
| `Check.PRECONDITION_OPTIONS` | `isik.E003`, `isik.W001` | precondition options that are invalid, or undo each other |
| `Check.RELATION_LOCKS` | `isik.W002` | a relation a version covers whose lock trigger isn't installed ([concurrency](db/concurrency.md)) |
| `Check.VERSION_READS` | `isik.E004` | a write asking `If-Match` with no read handing out the version |
| `Check.IDEMPOTENCY` | `isik.E005` | a routed write that honors no `Idempotency-Key` ([coverage](../../drf/coverage.md)) |
| `Check.SINGLETONS` | `isik.E006` | a flattened singleton no unique constraint proves ([flattened_singleton_related](../../drf/serializers/flattened_singleton_related.md)) |
| `Check.PRECONDITIONS` | `isik.E007` | a routed write to one object that asks no `If-Match` ([coverage](../../drf/coverage.md)) |
| `Check.HISTORY_INDEXES` | `isik.E008` | an event model without its `(pgh_obj, -pgh_id)` index ([history](db/history.md)) |
| `Check.EXEMPTIONS` | `isik.E009` | an exemption loading the project didn't see ([exemptions](../../../common/utils/exemptions.md)) |
| `Check.DOCUMENTATION` | `isik.E010` | a field without `help_text` or `db_comment` |
| `Check.NOT_ATOMIC` | `isik.E011` | a view served outside `ATOMIC_REQUESTS` that doesn't say why ([atomic](atomic.md)) |
| `Check.KEPT_FIELD_CONDITIONS` | `isik.E013` | a trigger condition comparing `version` or `updated_at` ([conditions](db/conditions.md)) |
| `Check.TRUNCATE_PROTECTION` | `isik.E015` | a table whose rows a `pgtrigger.Protect` keeps from a DELETE, and that nothing keeps from a TRUNCATE ([ProtectTruncate](db/README.md)) |
| `Check.NOTIFICATIONS` | `isik.E014`, `isik.W004`-`isik.W009` | a notifications setting or kind declaration that can't work; a declared kind the database retired; a snapshot field that looks secret; nothing starting a fan-out; a webhook sent inside the writing request; endpoints keyed to a user with no owner field; a declared kind with no policy row ([notifications](../notifications/kinds.md)) |
| `Check.LABELS` | `isik.E016` | a notification kind, feature or setting with no `label`, which a client listing them could only show by its name; an inbox kind with no `message` ([labels and messages](../notifications/kinds.md#what-a-person-reads-labels-and-messages)) |
| `Check.DECLARED_NAMES` | `isik.E019` | **off unless turned on** (`{CheckOption.ENABLED: True}`): each name of `CheckOption.NAMES` - a set of `Name` members, every one by default - that the project's models leave Django to generate: tables, indexes, related names, related query names, join tables, through models, verbose names. It takes `CheckOption.INHERITED_FROM_LIBRARIES` too ([names](db/names.md)) |
| `Check.META_INHERITANCE` | `isik.E020` | a model whose own `Meta` drops options an abstract base's `Meta` declares - ordering, constraints, indexes, triggers, `get_latest_by` and the rest - because it doesn't inherit it: Django takes a model's `Meta` whole. An option the model declares again is its own ([models](db/models.md)) |
| `Check.IDENTIFIERS` | `isik.E018` | a table, column, constraint or index name of the project's models longer than the 63 characters Postgres keeps - it cuts one without a word ([constraints](db/constraints.md#notes)) |
| `Check.CONSTRAINT_MESSAGES` | `isik.E021` | a constraint of the project's models answering a violation with Django's default, `Constraint "<name>" is violated.` - its name, not what it refuses. A `UniqueConstraint` over plain fields with no condition answers already; one that shouldn't say anything takes `NoViolationMessage(reason=...)` ([constraints](db/constraints.md#what-a-refused-row-is-told)) |
| `Check.SCOPED_KEYS` | `isik.E025` | a plain `ForeignKey` or `OneToOneField` between two models scoped by the same field, a `ScopedForeignKey` to a model scoped by another or keyed by something other than a UUID, and a `ScopedModel` naming no scope field of its own ([scopes](db/scopes.md)) |
| `Check.SYNC` | `isik.E027` | a sync setting or `syncs()` declaration that can't work: unknown `ISIK["DJANGO"]["SYNC"]` keys, a push backend or limit that can't work, retention shorter than the offline period, a synced model whose REST representation nests or leaves out its key or scope, whose ETag moves with nothing the log hears of, or whose create can't take a client's id ([sync](../sync/README.md)) |
| `Check.INBOUND` | `isik.E028` | an inbound setting or source declaration that can't work: unknown `ISIK["DJANGO"]["INBOUND"]` keys, no `BACKOFF` or `STRANDED_AFTER`, one partition hook without the other, a source with no verifier or no way to read its id or type, a source naming no partition in a partitioned project (or one in a project with none), a handler for a source not declared ([inbound](../inbound/README.md)) |
| `Check.ACCOUNTS` | `isik.E029` | account deletion that can't work or would leave a person's rows behind: unknown `ISIK["DJANGO"]["ACCOUNTS"]` keys, no `DELETION_AFTER` (or one whose path imports nothing), a backend that can't be made, a user model that isn't a `DeletableAccount`, a registration that can't find its rows, anonymizing with nothing said of the user model, and a key to the user model that isn't `CASCADE`, `SET_NULL` or registered ([accounts](../accounts/README.md)) |
| `Check.APPEND_ONLY_HISTORY` | `isik.E030` | a history whose events can be edited, not saying why: an event model - tracked by `track_events()`/`track_history()` or a bare `pghistory.track()` - whose table lacks `APPEND_ONLY_TRIGGERS` (refusing an update, a delete and a TRUNCATE), unless it was tracked with `append_only=EditableHistory(reason=...)` ([history](db/history.md)) |
| `Check.SCHEDULING` | `isik.E031` | a scheduled task that can't run or can't be what it says: unknown `ISIK["DJANGO"]["SCHEDULING"]` keys, a project declaring a name isik's task has or changing one nothing declares, a task with no schedule (isik's own with none of isik's, until the project gives one), a task letting staff switch its restart mode with nothing to keep, and a task state model with no history ([scheduling](../scheduling/README.md)) |
| `Check.RICH_TEXT` | `isik.E032` | a `RichTextField` whose format isn't a `Format` or doesn't import, or showing attachments while `isik.django.apps.attachments` isn't installed ([richtext](db/richtext.md)) |
| `Check.SCHEDULED_TASK_DESCRIPTIONS` | `isik.E033` | **off unless turned on** (`{CheckOption.ENABLED: True}`): a declared scheduled task without a `title` or a `description` ([scheduling](../scheduling/README.md#requiring-titles-and-descriptions)) |
| `Check.PERMISSIONS` | `isik.E034` | a key of `ISIK['DJANGO']['PERMISSIONS']` it doesn't know, a path that can't be imported, or declarations that can't be a vocabulary ([permissions](../permissions/README.md#settings---isikdjangopermissions)) |
| `Check.EXPORTS` | `isik.E036` | a key of `ISIK['DJANGO']['EXPORTS']` it doesn't know or one required and missing, a setting that can't be used, an unregistered user model or model keyed to it, a registration that can't find its rows or names a field its model doesn't have, and a secret field neither `secret=` nor `fields=` names ([exports](../exports/README.md#what-the-check-holds-you-to)) |
| `Check.REFERENCES` | `isik.E037`, `isik.W011` | a rich text reference that names no model, shows or searches nothing, fixes a filter its viewset doesn't declare, or has a mention that can't be typed; a field taking an unregistered kind, closing a mention with what opens one, or whose schema has no reference node - and, warned of, a reference nobody can find a row of ([richtext](db/richtext.md#references)) |
| `Check.HASHED_HISTORY` | `isik.E039` | a history keeping digests of a column (`hashed=`) while `ISIK['DJANGO']['HISTORY']['DIGEST_KEY']` is unset, which refuses every write it records ([history](db/history.md#a-secrets-change-without-its-value---hashed)) |
| `Check.CHOICE_RULES` | `isik.E026` | a field with choice rules (`with_choice_rules()`, `EnumField(..., retired=, transitions=)`) on a model other than a managed, concrete `FullCleanOnSaveModel` ([choices](db/choices.md)) |
| `Check.FEATURES` | `isik.E017` | a features setting or declaration that can't work: unknown `ISIK["DJANGO"]["FEATURES"]` keys, settings with no overrides model or an untracked one, a holder key that cascades, a setting that could be None without a `null_label`, or one with a `null_label` whose field can't be None, whose default isn't None, or whose choices already name None, an `OnHolder` field the holder lacks, a feature nothing reads ([features](../features/README.md)) |

## Options

- `CheckOption.ENABLED` - `True` by default; `False` turns the check off.
- `CheckOption.SEVERITY` - `Severity.ERROR` or `Severity.WARNING`, over the check's own. The messages
  keep their ids, so a check run as a warning still reports as `isik.E0xx` - integrate with
  `Severity.WARNING`, fix what it reports, then remove the line to make it an error again.
  `manage.py check` fails only on errors unless run with `--fail-level WARNING`.
- `CheckOption.URLCONFS` - for a check over routed views: the urlconfs to walk, one or a list. Every urlconf the
  project serves by default (`project_urlconfs()`: `ROOT_URLCONF`, and each django-hosts host's).
  A list leaving a served one out is a warning, `isik.W003`, naming it - a check that can't see a
  urlconf passes it without saying so otherwise.
- `CheckOption.APPS` - for a check over models (`Check.HISTORY_INDEXES`, `Check.DOCUMENTATION`,
  `Check.KEPT_FIELD_CONDITIONS`): app labels. The project's
  own apps by default - `project_app_configs()`: every installed app not installed as a library, and
  not isik's.
- `CheckOption.INHERITED_FROM_LIBRARIES` - for `Check.DOCUMENTATION`: `True` by default, so every field is checked.
  `False` leaves out the fields a model inherits unchanged from an installed library's abstract base -
  `AbstractUser`'s `username`, an OAuth application's `client_id`, a tenant mixin's `schema_name` -
  whose description is the library's to write, not the project's. A field the project declares again -
  by hand or with [`redeclare()`](db/fields.md) - and one from its own abstract base, are still checked.

A key that isn't a `Check`, an option that isn't a `CheckOption` or that the check doesn't take, or a
severity that isn't a `Severity` - a string for any of them included - is an error: `isik.E012`.

## documentation - `isik.E010`

Every field of the project's own models says what it holds: in `help_text`, which the API schema and
the admin show, and - for a field with a column of a managed model - in `db_comment`, which someone
reading the database sees. There is no way out per field - an exemption given as either answers
neither. What a project decides is which fields are checked, in one place:

```python
ISIK = {"DJANGO": {"CHECKS": {Check.DOCUMENTATION: {}}}}                                              # every field (the default)
ISIK = {"DJANGO": {"CHECKS": {Check.DOCUMENTATION: {CheckOption.INHERITED_FROM_LIBRARIES: False}}}}   # the project's own fields
ISIK = {"DJANGO": {"CHECKS": {Check.DOCUMENTATION: {CheckOption.ENABLED: False}}}}                    # none
```

With every field checked, a field a model inherits from a library's abstract base - `AbstractUser`'s
`first_name` - is described by declaring it again with [`redeclare()`](db/fields.md), which keeps the
library's definition and changes only what it's given:

```python
class User(AbstractUser):
    first_name = redeclare(AbstractUser.first_name, help_text="What the person is called first.", db_comment="...")
    is_staff = redeclare(AbstractUser.is_staff, db_comment="Whether the person can sign in to the admin.")
```

isik's own models pass it with every field checked.

Left out: fields Django adds itself (an implicit `id`, a parent link), a many-to-many's `db_comment`
(it has no column), and proxies, auto-created models, and the models isik or pghistory generate.
`documentation_problems(app_configs, inherited_from_libraries=True)` (`isik.django.apps.common.db.documentation`)
lists the fields.

## Upgrading to 0.30

Every check is on, and the new ones (`E005`-`E011`) are errors. A project adopting 0.30 either fixes
what they report, or runs it as a warning - `{CheckOption.SEVERITY: Severity.WARNING}` - or turns it
off, with the reason in a comment beside it, until it can.
