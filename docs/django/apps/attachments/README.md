# attachments

`isik.django.apps.attachments` (`isik[richtext]`) - files a rich text document's images show, each stored once, and
which rows' text shows which.

```python
INSTALLED_APPS = [..., "django.contrib.contenttypes", "isik.django.apps.attachments"]
```

## Models

- `Attachment` - a stored file: `file`, `content_type`, `size`, `sha256` (unique - the same bytes are stored once).
  It's stored at `attachments/<sha256[:2]>/<sha256><extension>` (`attachment_path`). Who uploaded it is its
  history's to say: `@track_events()` on the project's own.
- `AttachmentUse` - that one row's rich text shows an attachment: `attachment` (`PROTECT` - one in use can't be
  deleted), `holder_type`, `holder_id`, `field`. Unique on those four, holder first, so "what does this row's text
  show" reads its index.

Each is swappable: a project subclasses `AbstractAttachment` / `AbstractAttachmentUse` (`bases.py`) and names its own
in `ISIK['DJANGO']['ATTACHMENTS']` - `ATTACHMENT_MODEL`, `USE_MODEL`. `get_attachment_model()` and
`get_attachment_use_model()` read them.

## Storing

`store_attachment(file, *, content_type=None)` (`files.py`) - the attachment holding `file`'s bytes, stored now or the
one already holding them. `content_type` is its media type, else the upload's, else `application/octet-stream`. An
image node carries the attachment's id in its `attachment` attribute; the URL it's served at is the project's to
make when it renders.

## Uses

A `RichTextField(attachments=True)` writes its row's uses at each save - one per attachment its document shows - and
removes them when the row is deleted, a cascade's deletes included (`uses.py`):

- `uses_of(instance, field_name=None)` - the uses a row's text writes.
- `sync_uses(instance, field)` - writes one field's uses again.
- `attachment_use_drift(repair=False)` - where the uses and the documents disagree, one sentence each: a row whose
  uses aren't what its text shows, and uses of a row that's gone. A queryset's `update()` or `delete()`, and SQL of
  the project's own, write no uses; `repair=True` sets each right.

## Sweeping

`sweep_unused_attachments(older_than)` - deletes each attachment no text shows that was stored longer than
`older_than` (a `timedelta`) ago, and its file once that commits. A file uploaded into a draft not yet saved is
younger, and stays. The project runs it from a task of its own, at the age it chooses.
