# documents

`isik.django.apps.documents` (`isik[richtext]`) - documents edited in the database, each a key with numbered versions:
a draft until it's published, frozen from then on, holding one rich text per language. Terms, a privacy policy.

```python
INSTALLED_APPS = [..., "isik.django.apps.attachments", "isik.django.apps.documents"]
```

## Models

- `Document` - `key`, a slug unique per document: `terms`, `privacy`.
- `DocumentVersion` - `document`, `number` (unique per document), `note`, `status` (`Status.DRAFT` /
  `Status.PUBLISHED`).
- `DocumentText` - `version`, `language` (unique per version), `body` - a `RichTextField(attachments=True)` in the
  project's format ([richtext](../common/db/richtext.md)).

Each is swappable: a project subclasses `AbstractDocument`, `AbstractDocumentVersion`, `AbstractDocumentText`
(`bases.py`) and names its own in `ISIK['DJANGO']['DOCUMENTS']` - `DOCUMENT_MODEL`, `VERSION_MODEL`, `TEXT_MODEL`.
Who published a version and when is its history's to say - `@track_events()` on the project's own.

## Frozen once published

Triggers hold it, whatever writes:

- A published version can't be changed or deleted (`FrozenOncePublished`) - a draft changes and goes freely, its
  texts with it.
- A published version's texts can't be added, changed or deleted (`FrozenWithVersion`).

## Helpers

- `document.new_draft(note="")` - a new draft numbered after its last, holding no text.
- `version.new_draft(note="")` - the same, holding a copy of each of the version's texts.
- `version.publish()` - publishes the draft.
- `document.current_version()` - the version in force: the published one numbered highest. A project's own model
  says otherwise by overriding it - from an effective date of its own.
- `document.published_versions()`.
- `version.text(language)` - its text in `language`, else in its base (`pt` for `pt-br`), else in
  `settings.LANGUAGE_CODE` or its base, else None.
