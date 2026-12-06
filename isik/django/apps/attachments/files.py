"""Storing an uploaded file as an attachment - `store_attachment()`, the same bytes stored once - and sweeping away
the ones no text shows, `sweep_unused_attachments()`."""

import hashlib

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from isik.django.apps.attachments.swapping import get_attachment_model, get_attachment_use_model


def store_attachment(file, *, content_type=None):
    """
    The attachment holding `file`'s bytes - a Django `File`, an upload - stored now, or the one already holding
    them. `content_type` is its media type, else the upload's, else `application/octet-stream`.
    """
    digest, size = hashlib.sha256(), 0
    for chunk in file.chunks():
        digest.update(chunk)
        size += len(chunk)
    sha256 = digest.hexdigest()
    model = get_attachment_model()
    existing = model._default_manager.filter(sha256=sha256).first()
    if existing is not None:
        return existing
    attachment = model(
        sha256=sha256,
        size=size,
        content_type=content_type or getattr(file, "content_type", None) or "application/octet-stream",
    )
    field = model._meta.get_field("file")
    attachment.file = field.storage.save(field.generate_filename(attachment, file.name), file)
    try:
        with transaction.atomic():
            attachment.save()
    except (IntegrityError, ValidationError):
        field.storage.delete(attachment.file.name)
        # Stored by another upload of the same bytes meanwhile - its validation or its insert meeting that row.
        stored = model._default_manager.filter(sha256=sha256).first()
        if stored is None:
            raise
        return stored
    return attachment


def sweep_unused_attachments(older_than):
    """
    Deletes each attachment no text shows that was stored longer than `older_than` (a `timedelta`) ago, and its
    file once that commits - a file uploaded into a draft not yet saved is younger, and stays. Returns how many.
    """
    model = get_attachment_model()
    unused = model._default_manager.filter(created_at__lt=timezone.now() - older_than).exclude(
        pk__in=get_attachment_use_model()._default_manager.values("attachment")
    )
    with transaction.atomic():
        doomed = list(unused.select_for_update(skip_locked=True).values_list("pk", "file"))
        model._default_manager.filter(pk__in=[pk for pk, _ in doomed]).delete()
        storage = model._meta.get_field("file").storage
        names = [name for _, name in doomed if name]
        transaction.on_commit(lambda: [storage.delete(name) for name in names])
    return len(doomed)
