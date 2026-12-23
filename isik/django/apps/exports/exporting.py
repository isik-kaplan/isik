"""
A person's exports - asked for, written, downloaded, swept:

    export = request_export(user)                       # the person's own; staff: request_export(user, asked_by=staff)
    may_download(request.user, export)                  # True for the person alone, while it's ready
    sweep_exports()                                     # from the beat

An export is written by the Celery task `isik.exports.build` once the asking transaction commits.
"""

import logging
import tempfile

from django.core.files import File
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from isik._internal.translation import gettext as _
from isik.django.apps.exports import conf
from isik.django.apps.exports.bases import UNDER_WAY, ExportStatus
from isik.django.apps.exports.signals import export_failed, export_ready
from isik.django.apps.exports.swapping import get_export_model


logger = logging.getLogger(__name__)
# How much of a failure an export keeps - its class and the start of its text; the rest goes to the log.
ERROR_LENGTH = 255


class ExportRefused(Exception):
    """
    An export that can't be asked for now. `reason` is "in_progress" (one of the person's is on its way) or
    "too_soon" (this asker's last one is within EVERY); `retry_at` is when it can be, or None for once that one ends.
    """

    def __init__(self, reason, retry_at=None):
        self.reason = reason
        self.retry_at = retry_at
        messages = {
            "in_progress": _("An export of this person is already on its way."),
            "too_soon": _("An export was made too recently - ask again later."),
        }
        super().__init__(messages[reason])


def _asked_alike(model, user, by_staff):
    # The person's own exports and staff's for them each count against their own kind alone.
    return model._default_manager.filter(user=user, by_staff=by_staff)


def request_export(user, asked_by=None):
    """
    Queues an export of `user`'s data - asked by `asked_by`, staff, or the person themselves when None. Refused while
    one is on its way, or within EVERY of the last one asked alike that didn't fail. Returns the export.
    """
    model = get_export_model()
    with transaction.atomic():
        if model._default_manager.filter(user=user, status__in=UNDER_WAY).exists():
            raise ExportRefused(reason="in_progress")
        last = (
            _asked_alike(model, user, by_staff=asked_by is not None)
            .exclude(status=ExportStatus.FAILED)
            .order_by("-created_at")
            .values_list("created_at", flat=True)
            .first()
        )
        every = conf.period("EVERY")
        if last is not None and last + every > timezone.now():
            raise ExportRefused(reason="too_soon", retry_at=last + every)
        try:
            with transaction.atomic():
                export = model._default_manager.create(user=user, asked_by=asked_by, by_staff=asked_by is not None)
        except IntegrityError:
            # Another request queued one between the look and the write.
            raise ExportRefused(reason="in_progress") from None
        transaction.on_commit(lambda: _send_build(export.pk))
    return export


def _send_build(pk):
    from isik.django.apps.exports.tasks import build

    build.delay(str(pk))


def build_export(pk):
    """Writes the export `pk`'s zip, if it's queued - and says it's ready, or failed. Returns the export."""
    model = get_export_model()
    claimed = model._default_manager.filter(pk=pk, status=ExportStatus.QUEUED).update(
        status=ExportStatus.BUILDING, started_at=timezone.now()
    )
    export = model._default_manager.get(pk=pk)
    if not claimed:
        return export
    storage = export.file.storage
    try:
        keep_for = conf.period("KEEP_FOR")
        with tempfile.TemporaryFile() as out:
            conf.backend().write(export, out)
            name = storage.save(f"exports/{export.pk}.zip", File(out))
        _ready(export, storage, name, keep_for)
    except Exception as error:
        logger.exception("The export %s couldn't be written.", pk)
        _fail(export, error)
    export.refresh_from_db()
    return export


def _ready(export, storage, name, keep_for):
    """Ends `export`'s build as ready, its zip `name` - deleted where it ends otherwise, given up on, say."""
    try:
        now = timezone.now()
        ready = _finish(export, ExportStatus.READY, file=name, ready_at=now, expires_at=now + keep_for)
    except Exception:
        storage.delete(name)
        raise
    if not ready:
        storage.delete(name)


def _finish(export, status, **fields):
    """Ends `export` as `status`, with `fields` - unless it isn't on its way any more. True when it was."""
    model = type(export)
    with transaction.atomic():
        ended = model._default_manager.filter(pk=export.pk, status__in=UNDER_WAY).update(status=status, **fields)
        if ended:
            signal = export_ready if status == ExportStatus.READY else export_failed
            transaction.on_commit(lambda: signal.send(sender=model, export=model._default_manager.get(pk=export.pk)))
    return bool(ended)


def _fail(export, error):
    return _finish(export, ExportStatus.FAILED, error=f"{type(error).__name__}: {error}"[:ERROR_LENGTH])


def delete_zip(sender, instance, **kwargs):
    """Deletes a deleted export's zip, once the deleting transaction commits - its person's account going, say."""
    if instance.file:
        storage, name = instance.file.storage, instance.file.name
        transaction.on_commit(lambda: storage.delete(name))


def may_download(user, export):
    """Whether `user` may download `export`: theirs alone, while it's ready and kept."""
    return (
        user is not None
        and user.is_authenticated
        and str(user.pk) == str(export.user_id)
        and export.status == ExportStatus.READY
        and bool(export.file)
        and export.expires_at > timezone.now()
    )


def sweep_exports(now=None):
    """
    Deletes the zip of each ready export past its `expires_at`, marking it expired - one whose zip can't be deleted
    is logged and stays ready for the next sweep - and fails each export queued or building longer than
    GIVE_UP_AFTER: one whose task was lost, or whose worker stopped. Returns (expired, given up).
    """
    now = timezone.now() if now is None else now
    model = get_export_model()
    expired = 0
    for export in model._default_manager.filter(status=ExportStatus.READY, expires_at__lte=now).order_by("expires_at"):
        try:
            export.file.storage.delete(export.file.name)
        except Exception:
            logger.exception("The export %s's zip couldn't be deleted.", export.pk)
            continue
        model._default_manager.filter(pk=export.pk).update(file="", status=ExportStatus.EXPIRED)
        expired += 1
    given_up = 0
    give_up_after = conf.period("GIVE_UP_AFTER")
    if give_up_after is not None:
        since = now - give_up_after
        stuck = model._default_manager.filter(
            Q(status=ExportStatus.QUEUED, created_at__lte=since)
            | Q(status=ExportStatus.BUILDING, started_at__lte=since)
        )
        for export in stuck:
            given_up += _fail(export, TimeoutError(_("It wasn't written within GIVE_UP_AFTER.")))
    return expired, given_up
