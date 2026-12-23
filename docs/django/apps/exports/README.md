# Exports

`isik.django.apps.exports` exports a person's data for them. The export is a zip holding one JSON file per registered
model, the files they uploaded, and an HTML page they can read. The person asks for one, or staff ask on their behalf.
Either way it's the person's alone to download. A Celery task writes it, and a scheduled sweep deletes it once its
time is up.

```python
INSTALLED_APPS = [..., "isik.django.apps.exports"]
```

## The setting

```python
ISIK["DJANGO"]["EXPORTS"] = {
    "MODEL": "privacy.DataExport",
    "STORAGE": "private",
    "EVERY": timedelta(days=1),
    "KEEP_FOR": "privacy.site_decides.export_kept_for",
    "GIVE_UP_AFTER": timedelta(hours=1),
    "BACKEND": "privacy.exports.Export",
    "EXPORTED": "privacy.exported",
    "SECRET_FIELDS": ["encrypted_fields.fields.EncryptedCharField"],
}
```

- `MODEL`: the project's export model.
- `STORAGE`: the alias in `STORAGES` the zips are written to. Point it at a private storage, since a zip holds a
  person's data.
- `EVERY`: the shortest time between one asker's exports of a person. The person's own exports and staff's exports
  for them are counted apart.
- `KEEP_FOR`: how long a ready zip is kept before the sweep deletes it.
- `GIVE_UP_AFTER`: how long an export may stay queued or building before the sweep marks it failed, so a lost task
  or a stopped worker doesn't block the person for good. Leave it unset to never give up.
- `BACKEND`: what writes a zip, as a class or its dotted path. `backends.Zip` unless set, or a subclass of it.
- `EXPORTED`: the module registering the project's models, imported when the app is ready.
- `SECRET_FIELDS`: field classes, or their dotted paths, whose values are secrets.

`EVERY`, `KEEP_FOR` and `GIVE_UP_AFTER` each take a timedelta, a callable taking nothing and answering one, or a
callable's dotted path. A callable is asked each time the value is needed, so the period can live where staff change
it. An answer that isn't a timedelta of none or more raises `ImproperlyConfigured`. `MODEL`, `STORAGE`, `EVERY` and
`KEEP_FOR` are required.

## The export model

The project declares it, on `AbstractDataExport`:

```python
from isik.django.apps.exports.bases import AbstractDataExport


class DataExport(AbstractDataExport):
    pass
```

Each row is one export:

- `user`: whose data it is.
- `asked_by`: the staff member who asked for it. It's null when the person asked, or once that staff member's
  account is deleted.
- `by_staff`: whether staff asked for it. It's kept when `asked_by`'s account goes, so a staff export never turns
  into the person's own.
- `status`: `queued`, `building`, `ready`, `failed` or `expired`.
- `file`: the zip, on `STORAGE`, while it's ready.
- `error`: the failure's class and the start of its text. The traceback goes to the log, never here.
- `created_at`, `started_at`, `ready_at` and `expires_at`.

A constraint lets a person have one export queued or building at a time. Deleting a row deletes its zip once the
transaction commits. Deleting an account deletes the person's exports, with their zips, under either deletion backend.

## Asking, writing, sweeping

```python
from isik.django.apps.exports.exporting import ExportRefused, may_download, request_export, sweep_exports

export = request_export(request.user)                  # the person's own
export = request_export(person, asked_by=request.user)  # staff's, for them
```

- `request_export(user, asked_by=None)` queues an export and sends the task `isik.exports.build` once the transaction
  commits.
  - It raises `ExportRefused` while one of the person's exports is queued or building: `reason` is `"in_progress"`
    and `retry_at` is None.
  - It also raises it within `EVERY` of the last export asked the same way that didn't fail: `reason` is `"too_soon"`
    and `retry_at` is when one can be asked.
- `build_export(pk)` is what the task runs. It writes a queued export's zip, sets `expires_at` to `ready_at` plus
  `KEEP_FOR`, and sends `export_ready`. If writing fails, it marks the export failed and sends `export_failed`. An
  export given up on while it was being written stays failed, and its zip is deleted.
- `sweep_exports(now=None)` runs as the scheduled task `isik.exports.sweep`, which the project gives a schedule. It
  deletes the zip of each ready export past `expires_at` and marks it expired. A zip that can't be deleted is logged,
  and its export stays ready for the next sweep without holding back the others. The sweep also fails each export
  queued or building longer than `GIVE_UP_AFTER`. It returns `(expired, given up)`.

## Telling the person, and the download

The signals in `isik.django.apps.exports.signals`, `export_ready(sender=model, export)` and
`export_failed(sender=model, export)`, are sent once the transaction writing the export commits. The project tells
the person: by mail to their own address, with a link to the download.

`views.download(request, pk)` streams the zip as an attachment. It answers 404 to everyone else, so an export's
existence says nothing. The project mounts it:

```python
path("exports/<uuid:pk>/download/", download, name="export-download")
```

`may_download(user, export)` is what the view asks: True for the person alone, signed in, while the export is ready
and before `expires_at`. A view of the project's own, one refusing while staff act as someone else for example,
wraps it.

## What a person's data is: `exported()`

```python
from isik.django.apps.exports.registry import exported

exported(User, secret=["totp_secret"])
exported(Invoice, via="account__owner", label="Invoices")
exported(Upload, files=lambda upload: [upload.file, upload.thumbnail])
exported(Message, rows=lambda user: Message.objects.filter(sent_to=user.email))
exported(AuditEntry, nothing=True)
```

Each registered model is a topic of the export:

- **Rows.** The person's rows are found by the model's one key to the user model, by the lookup `via` names, or by
  `rows(user)`, a queryset of them. Give `via` or `rows`, not both.
- **Heading.** `label` heads the topic on the page. The model's plural name is the default.
- **Fields.**
  - By default a row holds every concrete field except the secret ones.
  - A field is secret when `secret` names it, when it's the user model's `password` or `session_epoch`, when it's of
    a `SECRET_FIELDS` class, or when its name ends in "password".
  - `fields` names exactly the fields a row holds instead, a secret one included.
- **Keys and files.**
  - A key to the user model is `"you"` where it's the person and null where it's someone else, so another person
    is never named. Any other key is its row's id.
  - A file field is its file's name.
- **Custom rows.** `serialize(row)` answers a row's dict instead of all of that.
- **Row files.** `files(row)` answers the files a row holds, as its `FieldFile`s. By default they're its file fields that have a file.
- **Nothing personal.** `nothing=True` says a model holds nothing of a person's.

isik registers its own tables itself, for each app installed:

- notification preferences and inbox items, an inbox item without the ids of who acted or of its delivery;
- devices, without their push token and keys;
- features granted and settings, where the holder is the user model;
- exports and idempotency claims, as holding nothing.

## The zip: `backends.Zip`

A zip holds:

- `index.html`: the page the person reads, rendered from `isik/exports/index.html` with autoescaping;
- `<app_label.model>.json` for each topic: a list of its rows;
- each row's files at `files/<app_label.model>/<row id>/<field>/<name>`.

Every path in it is reduced to safe parts: a name's last part, with control characters removed. Two files at one
path fail the export, as two extra files of the same name would.

A subclass adds what a law asks for that isn't a row, such as a cover letter, the purposes data is held for, or what a
third party holds:

```python
class Export(Zip):
    index_template = "privacy/export.html"

    def extra_files(self, user):
        return [("purposes.txt", render_to_string("privacy/purposes.txt").encode())]
```

These are the methods a subclass can override:

- `topics(user)`: a `Topic(name, label, rows, files)` per registered model.
- `extra_files(user)`: `(path, bytes or File)` pairs beyond the topics.
- `index_context(user, topics)`: what the page is rendered with. That's `user`, `topics`, `written_at`, `language`, and
  the page's words in the active language: `title`, `intro` and `nothing`.
- `write(export, out)`: writes the whole zip to a binary file.

## What the check holds you to

`isik.E036` (`Check.EXPORTS`) refuses:

- a key of the setting it doesn't know, or one required and missing;
- a model that isn't an `AbstractDataExport`;
- a `STORAGE` missing from `STORAGES`;
- a period that's neither a timedelta of none or more nor a callable, or that can't be imported;
- a backend that can't be made or has no `write`;
- `SECRET_FIELDS` that can't be imported;
- the user model unregistered;
- **every model with a key to the user model** that isn't registered (history tables are left out);
- a registration that can't find its rows, or names a field its model doesn't have;
- a secret field that neither `secret` nor `fields` names, so a secret is never exported unseen.

A callable period is never asked here, because it may read a row that isn't there yet.
