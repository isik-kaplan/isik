# attachments

`isik.django.apps.attachments` (`isik[richtext]`) - files kept in libraries declared in code, which rows show which,
and sweeping the ones nothing shows.

```python
INSTALLED_APPS = [..., "django.contrib.contenttypes", "isik.django.apps.attachments"]
ISIK = {"DJANGO": {"ATTACHMENTS": {"LIBRARIES": "project.libraries"}}}
```

## Libraries

Declared in code, like the permission vocabulary, in the module `ISIK['DJANGO']['ATTACHMENTS']['LIBRARIES']` names
(`libraries.py`):

```python
from isik.django.apps.attachments.libraries import declare_library

LEGAL = declare_library(
    "legal",
    label=_("Legal documents"),
    add_permission="documents.manage_legal",
    content_types=["image/png", "image/jpeg", "image/webp"],
    max_size=5 * 1024 * 1024,
    sweep_after=timedelta(days=1),
)
BRAND = declare_library("brand", label=_("Brand"), add_permission="site.manage_settings")
SHARED = declare_library("shared", label=_("Shared"))
```

`declare_library(key, *, label=None, add_permission=None, content_types=None, max_size=None, sweep_after=None)` - a
rule left None holds nothing back. A file sits in any number of libraries, and each one's rules hold for it:

- `add_permission` - asked of a person adding a file to the library or taking one out, with `user.has_perm()`.
- `content_types`, `max_size` (bytes) - a file joining the library is of one of its types and within its size.
- `sweep_after` - how long a file stays unused before it's swept. None keeps it, and a library keeping its files
  keeps each file it holds: one is swept only where every library holding it sweeps, after the longest of their
  delays.
- Names - a file's name is unique in each library holding it, ignoring case (`Logo.png` is `logo.png`).

`library(key)` is the declared library, and `keys_of(libraries)` their keys - `EVERY_LIBRARY` being each declared.

## Models

- `Attachment` - a stored file: `name`, `alt` (a default - each rich text image may give its own), `storage` (the
  `settings.STORAGES` alias holding its bytes), `path` (where in it - unique there), `content_type`, `size`, and
  `unused_since`, which the database keeps: when its last use went, or it was stored, and null while anything
  shows it. Its bytes are never overwritten - a new image is a new attachment, so what a row showed stays what it
  shows. `attachment.url` is its storage's URL - signed where the storage signs - and `attachment.open()` its
  bytes.
- `AttachmentMembership` - that a library holds an attachment: `attachment`, `library` (a declared key), and
  `name`, the attachment's, kept by triggers - so `UNIQUE (library, lower(name))` holds whatever writes, and a
  rename a library refuses is refused by the database.
- `AttachmentUse` - that one row shows an attachment: `attachment` (`PROTECT` - one in use can't be deleted),
  `holder_label` (the row's concrete model, as its lower-case `app_label.model` - a plain column, no key to
  `ContentType` - `uses.label_of(model_or_row)` writes it, `uses.model_of(label)` reads it), `holder_id`, `field`.
  Unique on those four, holder first, so "what does this row show" reads its
  index; "what shows this file" reads `attachment`'s.

Each is swappable: a project subclasses `AbstractAttachment`, `AbstractAttachmentMembership` and
`AbstractAttachmentUse` (`bases.py`) and names its own in `ISIK['DJANGO']['ATTACHMENTS']` - `ATTACHMENT_MODEL`,
`MEMBERSHIP_MODEL`, `USE_MODEL`. Who uploaded, renamed or moved a file is its history's to say:
`@track_events(exclude=AbstractAttachment.BOOKKEEPING_FIELDS)` on the project's own - `unused_since` is a
bookkeeping field, moving neither the row's `ETag` nor its history.

## The fields showing them

```python
logo = AttachmentField(attachment_libraries=[BRAND], attachment_storage="public", null=True)
body = RichTextField(attachment_libraries=[LEGAL, SHARED], attachment_storage="private")
```

- `AttachmentField` - a key to an attachment, `PROTECT`ed.
- `RichTextField(attachment_libraries=...)` - its images show attachments: an image node carries the attachment's id in its
  `attachment` attribute, never a URL - the URL is its storage's, made on read.

Each takes:

- `attachment_libraries` - a list of libraries, or `EVERY_LIBRARY` (an `AttachmentField`'s unless given).
- `attachment_storage` - its uploads' `STORAGES` alias, `"default"` unless given.
- `attachment_upload_to` - a directory each upload gets one of its own id in (`attachments/<id>/<name>` unless
  given), or `attachment_upload_to(attachment, name)`.
- `attachment_storages` - the storages a file it shows may be in. Unset, any: a file it reuses is shown where it is. Else its
  own storage and these.

None shapes the column, so none goes into a migration. `full_clean()` refuses a file that doesn't exist, or one in
none of its libraries or outside its storages.

`field.store(file, *, attachment_libraries, name=None, alt="", content_type=None, by=None)` uploads through the field -
into `attachment_libraries`, in its storage at its `attachment_upload_to`, refused into a library it shows none of.

## What's done to them

Each in `files.py`, holding every library's rules, and asking a person's permission where `by` names one - none is
the project's own code, asking nothing:

- `store_attachment(file, *, libraries, name=None, alt="", content_type=None, storage="default",
  upload_to="attachments", by=None)` - stores `file` and has each library hold it. `name` is its name, else the
  file's; `content_type` its media type, else the upload's, else `application/octet-stream`. Refused, it leaves
  nothing behind: its bytes go with its row.
- `add_to_library(attachment, key, *, by=None)`, `remove_from_library(attachment, key, *, by=None)` - a file joining
  a library, or leaving one; moving it is both. Leaving is refused while something showing the file reaches it
  through that library alone - its field allows none of the libraries left.
- `rename_attachment(attachment, name, *, by=None)` - its name in each library holding it, and in its path: its bytes
  are copied to the new path, and the old deleted once that commits.
- `delete_attachment(attachment, *, by=None)` - out of each library holding it, and gone with its bytes once that
  commits. Refused while anything shows it.
- `libraries_of(attachment)` - the keys of the libraries holding it.

## The API

`AttachmentViewSet` (`drf.py`), staff only - DRF's `IsAdminUser` unless the project sets its own
`permission_classes`:

```python
router.register("attachments", AttachmentViewSet, basename="attachment")
```

| request | what it does |
|---|---|
| `GET attachments/` | newest first, each with its libraries - `?library=legal`, `?content_type=image/png` or `image/*`, `?unused=true` |
| `POST attachments/` | multipart `file`, `libraries`, `name`, `alt`, `field` - uploads it |
| `GET attachments/{id}/` | one, with what shows it - `uses: [{"model", "id", "field"}]` |
| `PATCH attachments/{id}/` | `{"name": ...}`, `{"alt": ...}` - renames it, or gives it new alt text |
| `DELETE attachments/{id}/` | deletes it - refused while anything shows it |
| `POST attachments/{id}/add-library/`, `remove-library/` | `{"library": key}` |

An upload naming a `field` (`"app_label.Model.field"`, one showing attachments) goes where that field puts its
uploads, in its libraries alone; one naming none goes to the view's `storage` at its `upload_to` - a subclass's to
set. Each library's rules hold, and its permission is asked of the caller: a refused permission is a 403, a refused
rule a 400 - `{"detail", "code"}`, the code saying which (`content_type`, `size`, `name_taken`, `in_use`,
`library`, `invalid_name`). `PATCH` and `DELETE` ask `If-Match` the attachment's `ETag`; every write honors an
`Idempotency-Key`.

## Uses

Each field showing attachments writes its row's uses at each save - one per attachment it shows - and removes them
when the row is deleted, a cascade's deletes included (`uses.py`):

- `uses_of(instance, field_name=None)` - the uses a row writes.
- `sync_uses(instance, field)` - writes one field's uses again.
- `attachment_use_drift(repair=False)` - where the uses, the rows and the libraries disagree, one sentence each: a
  row whose uses aren't what it shows, uses of a row that's gone, a row showing a file in none of its field's
  libraries, and a library holding files that isn't declared. A queryset's `update()` or `delete()`, and SQL of the
  project's own, write no uses; `repair=True` sets the uses right.

## Sweeping

`sweep_unused_attachments()` deletes each attachment nothing shows that its libraries let go - unused for the
longest `sweep_after` of the libraries holding it, where each sweeps, and at once where none holds it - and its
bytes once that commits. A library never declared keeps what it holds. Returns how many. The project runs it from
a task of its own.
