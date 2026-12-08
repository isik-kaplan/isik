# documents

`isik.django.apps.documents` (`isik[richtext]`) - documents edited in the database, each a key with labelled versions:
a draft until it's published, frozen from then on, holding one rich text per language. Terms, a privacy policy.

```python
INSTALLED_APPS = [..., "isik.django.apps.attachments", "isik.django.apps.documents"]
```

## Models

- `Document` - `key`, a slug unique per document: `terms`, `privacy`.
- `DocumentVersion` - `document`, `label` (unique per document, in its document's [scheme](#versioning)), `note`,
  `status` (`Status.DRAFT` / `Status.PUBLISHED`), and `requires_reacceptance` - whether people who agreed to an
  earlier version agree to it again, `True` unless given: the project's to act on.
- `DocumentText` - `version`, `language` (unique per version), `body` - a `RichTextField(attachment_libraries=EVERY_LIBRARY)`
  in the project's format ([richtext](../common/db/richtext.md)). A project's own text narrows its libraries by
  redeclaring it: `body = redeclare(AbstractDocumentText.body, attachment_libraries=[LEGAL, SHARED])`.

Each is swappable: a project subclasses `AbstractDocument`, `AbstractDocumentVersion`, `AbstractDocumentText`
(`bases.py`) and names its own in `ISIK['DJANGO']['DOCUMENTS']` - `DOCUMENT_MODEL`, `VERSION_MODEL`, `TEXT_MODEL`.
Who published a version and when is its history's to say - `@track_events()` on the project's own.

## Documents of several kinds

A project holds one document model, and documents of several kinds (legal, help pages, announcements) are rows of
it with a `kind` of the project's own. Its keys can be unique within each kind: `key` is redeclared not unique, and
a constraint holds it unique beside `kind`:

```python
from isik.django.apps.common.db import redeclare
from isik.django.apps.documents.bases import AbstractDocument


class Document(AbstractDocument):
    class Kind(models.TextChoices):
        LEGAL = "legal"
        HELP = "help"

    kind = models.CharField(max_length=20, choices=Kind, help_text="...", db_comment="...")
    key = redeclare(AbstractDocument.key, unique=False, db_comment="Its name in code - one per name in each kind.")

    class Meta(AbstractDocument.Meta):
        constraints = [models.UniqueConstraint(fields=["kind", "key"], name="document_one_key_per_kind")]
```

What a kind means is the project's to say, in its own queries and permissions: what signup asks a person to agree
to is the current version of each legal document -
`[document.current_version() for document in Document.objects.filter(kind=Document.Kind.LEGAL)]` - and writing
each kind can take a permission of its own.

## Frozen once published

Triggers hold it, whatever writes:

- A published version can't be changed or deleted (`FrozenOncePublished`) - a draft changes and goes freely, its
  texts with it.
- A published version's texts can't be added, changed or deleted (`FrozenWithVersion`).

## Versioning

A document's versions are labelled as its scheme says - `document.version_scheme()`, its model's `versioning`
unless a project's own model overrides it, for documents of some kind, say:

```python
from isik.django.apps.documents.versioning import INTEGER, SEMVER


class Document(AbstractDocument):
    versioning = INTEGER

    def version_scheme(self):
        return SEMVER if self.kind == "api" else self.versioning
```

- `INTEGER` - `1`, `2`, `3`: a whole number from 1, each draft the one after the highest. The default.
- `SEMVER` - `MAJOR.MINOR.PATCH`, a `-prerelease` after it if any (`2.0.0-rc.1`), sorted by semantic versioning's
  precedence; each draft's label given by hand.
- A project's own - a `VersionScheme`, or any object with its three methods: `validate(label)`, raising
  `ValidationError`; `sort_key(label)`, what it sorts by; and `next(labels)`, the label of the draft after the
  versions labelled `labels`, or None where each is given by hand.

## Helpers

- `document.new_draft(note="", label=None, requires_reacceptance=True)` - a new draft holding no text, labelled
  `label`, else its scheme's `next()`. A `ValidationError` refuses it where neither gives a label (code
  `label_required`), where the scheme refuses the label (`label`), and where the label doesn't come after every
  version's - drafts' too (`label_not_higher`).
- `version.new_draft(note="", label=None, requires_reacceptance=True)` - the same, holding a copy of each of the version's texts - each copy's
  [variables](../common/db/richtext.md#variables) unfrozen, to freeze as it's published.
- `version.publish()` - publishes the draft, first freezing each of its texts' snapshot variables - `field.freeze(text)`
  of each rich text field, the text's version seen published - in the same transaction.
- `document.current_version()` - the version in force: the published one its scheme sorts highest. A project's own model
  says otherwise by overriding it - from an effective date of its own.
- `document.published_versions()`.
- `version.text(language)` - its text in `language`, else in its base (`pt` for `pt-br`), else in
  `settings.LANGUAGE_CODE` or its base, else None.
