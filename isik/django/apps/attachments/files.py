"""
What's done to attachments - each holding every library's rules, and asking a person's permission where `by` names
one (none is the project's own code, asking nothing):

- `store_attachment()` - stores a file into libraries, where a field puts its uploads.
- `add_to_library()`, `remove_from_library()` - a file joining a library, or leaving one: moving it is both.
- `rename_attachment()` - its name, in each library and in its path.
- `delete_attachment()` - out of each library, and gone with its bytes.
- `sweep_unused_attachments()` - the files nothing shows, each where its libraries let it go.
"""

import posixpath
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from isik._internal.translation import gettext as _
from isik.django.apps.attachments.libraries import libraries, library
from isik.django.apps.attachments.swapping import get_attachment_model, get_membership_model


# Where a field puts its uploads unless it says otherwise - each file in a directory of its own id.
UPLOAD_TO = "attachments"


def upload_path(upload_to, attachment, name):
    """Where `attachment`, called `name`, is stored: `upload_to(attachment, name)`, or `<upload_to>/<id>/<name>`."""
    if callable(upload_to):
        return upload_to(attachment, name)
    return posixpath.join(upload_to, str(attachment.pk), name)


def _checked_name(name):
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ValidationError(
            _("%(name)r isn't a file name - give one without slashes.") % {"name": name}, code="invalid_name"
        )
    return name


def _may_change(declared, by):
    if by is not None and declared.add_permission is not None and not by.has_perm(declared.add_permission):
        raise PermissionDenied(
            _("Changing what the library %(library)s holds asks %(permission)s.")
            % {"library": declared.key, "permission": declared.add_permission}
        )


def _fits(declared, content_type, size):
    if declared.content_types is not None and content_type not in declared.content_types:
        raise ValidationError(
            _("The library %(library)s holds %(types)s - not %(type)s.")
            % {"library": declared.key, "types": ", ".join(declared.content_types), "type": content_type},
            code="content_type",
        )
    if declared.max_size is not None and size > declared.max_size:
        raise ValidationError(
            _("The library %(library)s holds files of %(max)s bytes at most - this is %(size)s.")
            % {"library": declared.key, "max": declared.max_size, "size": size},
            code="size",
        )


def _name_free(declared, name, attachment):
    taken = get_membership_model()._default_manager.filter(library=declared.key, name__iexact=name)
    if taken.exclude(attachment=attachment).exists():
        raise ValidationError(
            _("The library %(library)s has a file called %(name)s already.") % {"library": declared.key, "name": name},
            code="name_taken",
        )


def _join(attachment, declared, by):
    _may_change(declared, by)
    _fits(declared, attachment.content_type, attachment.size)
    _name_free(declared, attachment.name, attachment)
    get_membership_model()._default_manager.create(attachment=attachment, library=declared.key, name=attachment.name)


def store_attachment(
    file, *, libraries, name=None, alt="", content_type=None, storage="default", upload_to=UPLOAD_TO, by=None
):
    """
    The attachment holding `file` - a Django `File`, an upload - stored now in `storage` (a `settings.STORAGES`
    alias) at `upload_to`'s path, and held by each of `libraries`. `name` is its name, else the file's;
    `content_type` its media type, else the upload's, else `application/octet-stream`. Each library's rules hold
    for it, and its permission is asked of `by`.
    """
    declared = [library(each) for each in libraries]
    attachment = get_attachment_model()(
        name=_checked_name(name or posixpath.basename(file.name)),
        alt=alt,
        storage=storage,
        content_type=content_type or getattr(file, "content_type", None) or "application/octet-stream",
        size=file.size,
    )
    for each in declared:
        _may_change(each, by)
        _fits(each, attachment.content_type, attachment.size)
    target = storages[storage]
    attachment.path = target.save(upload_path(upload_to, attachment, attachment.name), file)
    try:
        with transaction.atomic():
            attachment.save()
            for each in declared:
                _join(attachment, each, by)
    except BaseException:
        target.delete(attachment.path)
        raise
    return attachment


def libraries_of(attachment):
    """The keys of the libraries holding `attachment`."""
    return set(get_membership_model()._default_manager.filter(attachment=attachment).values_list("library", flat=True))


def add_to_library(attachment, key, *, by=None):
    """Has the library `key` hold `attachment` too - its rules holding for it, its permission asked of `by`."""
    with transaction.atomic():
        _join(attachment, library(key), by)


def _reaching(attachment, remaining):
    """Each use of `attachment` no library of `remaining` lets reach it, as a sentence."""
    from isik.django.apps.attachments.uses import allowed_libraries, model_of

    found = []
    for use in attachment.uses.order_by("holder_id", "field"):
        model = model_of(use.holder_label)
        # A model no longer installed reaches it through no library.
        if model is not None and not allowed_libraries(model, use.field) & remaining:
            found.append(
                _("%(model)s %(pk)s's %(field)s shows it.")
                % {"model": model._meta.label, "pk": use.holder_id, "field": use.field}
            )
    return found


def _locked(attachment):
    get_attachment_model()._default_manager.select_for_update().get(pk=attachment.pk)


def remove_from_library(attachment, key, *, by=None):
    """
    Takes `attachment` out of the library `key` - its permission asked of `by` - refused while something showing it
    reaches it through that library alone.
    """
    declared = library(key)
    _may_change(declared, by)
    with transaction.atomic():
        _locked(attachment)
        reaching = _reaching(attachment, libraries_of(attachment) - {declared.key})
        if reaching:
            raise ValidationError(
                _("Something reaches it through the library %(library)s alone: %(uses)s")
                % {"library": declared.key, "uses": " ".join(reaching)},
                code="in_use",
            )
        get_membership_model()._default_manager.filter(attachment=attachment, library=declared.key).delete()


def rename_attachment(attachment, name, *, by=None):
    """
    Renames `attachment` - in each library holding it, asking each one's permission of `by`, and in its path: its
    bytes copied to the new path, and the old deleted once that commits.
    """
    _checked_name(name)
    for key in sorted(libraries_of(attachment)):
        declared = library(key)
        _may_change(declared, by)
        _name_free(declared, name, attachment)
    old, target = attachment.path, attachment.file_storage
    with target.open(old) as content:
        new = target.save(posixpath.join(posixpath.dirname(old), name), content)
    try:
        with transaction.atomic():
            attachment.name, attachment.path = name, new
            attachment.save(update_fields=["name", "path"])
    except BaseException:
        target.delete(new)
        attachment.refresh_from_db()
        raise
    transaction.on_commit(lambda: target.delete(old))


def delete_attachment(attachment, *, by=None):
    """
    Deletes `attachment` - taking it out of each library holding it, each one's permission asked of `by` - and its
    bytes once that commits. Refused while anything shows it.
    """
    for key in sorted(libraries_of(attachment)):
        _may_change(library(key), by)
    with transaction.atomic():
        _locked(attachment)
        reaching = _reaching(attachment, set())
        if reaching:
            raise ValidationError(_("Something shows it: %(uses)s") % {"uses": " ".join(reaching)}, code="in_use")
        target, path = attachment.file_storage, attachment.path
        attachment.delete()
        transaction.on_commit(lambda: target.delete(path))


def sweep_after(keys):
    """
    How long a file the libraries `keys` hold stays unused before it's swept - the longest of their `sweep_after`,
    nothing for a file none holds, and None where one keeps it: a library keeping its files, or one not declared.
    """
    delays = [libraries[key].sweep_after if key in libraries else None for key in keys]
    return None if None in delays else max(delays, default=timedelta(0))


def sweep_unused_attachments():
    """
    Deletes each attachment nothing shows that its libraries let go - unused for `sweep_after()` its libraries - and
    its bytes once that commits. Returns how many.
    """
    from django.contrib.postgres.aggregates import ArrayAgg

    model = get_attachment_model()
    sweeping = [key for key, declared in libraries.items() if declared.sweep_after is not None]
    kept = get_membership_model()._default_manager.filter(attachment=OuterRef("pk")).exclude(library__in=sweeping)
    now = timezone.now()
    with transaction.atomic():
        candidates = (
            model._default_manager.filter(unused_since__isnull=False)
            .exclude(Exists(kept))
            .select_for_update(skip_locked=True)
            .values_list("pk")
        )
        rows = (
            model._default_manager.filter(pk__in=[pk for (pk,) in candidates])
            .annotate(keys=ArrayAgg("memberships__library", filter=Q(memberships__isnull=False), default=[]))
            .values_list("pk", "unused_since", "keys", "storage", "path")
        )
        doomed = [(pk, storage, path) for pk, since, keys, storage, path in rows if since <= now - sweep_after(keys)]
        model._default_manager.filter(pk__in=[pk for pk, _, _ in doomed]).delete()
        transaction.on_commit(lambda: [storages[storage].delete(path) for _, storage, path in doomed])
    return len(doomed)
