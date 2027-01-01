"""
Which rows show which attachments - each field showing them (an `AttachmentField`, a
`RichTextField(attachment_libraries=...)`) writing its row's `AttachmentUse` rows as the row is saved, and removing
them as it's deleted, a cascade's deletes included.

A queryset's `update()` or `delete()`, and SQL of a project's own, write no uses; `attachment_use_drift()` says
where the uses, the rows and the libraries disagree, and `repair=True` sets the uses right.
"""

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import models
from django.db.models.functions import Cast
from django.db.models.signals import post_delete, post_save

from isik._internal.translation import gettext as _
from isik.django.apps.attachments.libraries import EVERY_LIBRARY, keys_of, libraries
from isik.django.apps.attachments.swapping import get_attachment_model, get_attachment_use_model, get_membership_model


# (model, field) for each concrete model's field showing attachments.
FOLLOWED = []


def follow(model, field):
    """Writes `model`'s uses of attachments as its rows are saved and deleted - `field` being one showing them."""
    FOLLOWED.append((model, field))
    # Connected once per model however many fields it follows - a receiver and sender connect once.
    post_save.connect(_saved, sender=model)
    post_delete.connect(_deleted, sender=model)


def _saved(sender, instance, **kwargs):
    for model, field in FOLLOWED:
        if model is sender:
            sync_uses(instance, field)


def _deleted(sender, instance, **kwargs):
    uses_of(instance).delete()


def allowed_libraries(model, field_name):
    """
    The keys of the libraries the field `field_name` of `model` shows files of - every library for a field gone, so
    a use it left behind reaches its file through any.
    """
    try:
        field = model._meta.get_field(field_name)
    except (AttributeError, FieldDoesNotExist):
        return keys_of(EVERY_LIBRARY)
    return field.allowed_libraries() if hasattr(field, "allowed_libraries") else keys_of(EVERY_LIBRARY)


def _normalized(ids):
    """{each id as the attachment model's key writes it: the id as given}, and the ids that are none."""
    key = get_attachment_model()._meta.pk
    normalized, invalid = {}, []
    for each in ids:
        try:
            normalized[str(key.to_python(each))] = str(each)
        except ValidationError:
            invalid.append(str(each))
    return normalized, invalid


def attachment_problems(ids, allowed, storages=None):
    """
    What's wrong with showing the attachments `ids` from the libraries `allowed` (keys) and - unless None - the
    storages `storages`, one sentence each: ids naming none, and attachments outside them.
    """
    normalized, invalid = _normalized(ids)
    # {pk: (its libraries' keys, its storage)} - None among the keys of one in no library, which no key allowed is.
    rows = {}
    found = get_attachment_model()._default_manager.filter(pk__in=list(normalized))
    for pk, key, storage in found.values_list("pk", "memberships__library", "storage"):
        rows.setdefault(str(pk), (set(), storage))[0].add(key)
    missing = sorted(invalid + [given for key, given in normalized.items() if key not in rows])
    problems = []
    if missing:
        problems.append(_("It shows attachments that don't exist: %(ids)s.") % {"ids": ", ".join(missing)})
    outside = sorted(normalized[key] for key, (keys, _storage) in rows.items() if not keys & allowed)
    if outside:
        problems.append(
            _("It shows attachments in none of %(libraries)s: %(ids)s.")
            % {"libraries": ", ".join(sorted(allowed)) or _("no library"), "ids": ", ".join(outside)}
        )
    elsewhere = sorted(
        normalized[key] for key, (_keys, storage) in rows.items() if storages and storage not in storages
    )
    if elsewhere:
        problems.append(
            _("It shows attachments kept outside %(storages)s: %(ids)s.")
            % {"storages": ", ".join(sorted(storages)), "ids": ", ".join(elsewhere)}
        )
    return problems


def label_of(model_or_instance):
    """The `holder_label` of a model's uses, or a row's - its concrete model's lower-case `app_label.model`."""
    return model_or_instance._meta.concrete_model._meta.label_lower


def model_of(label):
    """The model a `holder_label` names - None for one no longer installed."""
    try:
        return apps.get_model(label)
    except LookupError:
        return None


def uses_of(instance, field_name=None):
    """The uses of attachments `instance` writes - `field_name`'s alone, when given."""
    uses = get_attachment_use_model()._default_manager.filter(
        holder_label=label_of(instance), holder_id=str(instance.pk)
    )
    return uses if field_name is None else uses.filter(field=field_name)


def _shown(instance, field):
    return set(_normalized(field.shown(instance))[0])


def sync_uses(instance, field):
    """Writes the uses of `instance`'s `field` - one per attachment it shows, none else."""
    shown = _shown(instance, field)
    uses = uses_of(instance, field.name)
    uses.exclude(attachment_id__in=shown).delete()
    held = {str(pk) for pk in uses.values_list("attachment_id", flat=True)}
    use = get_attachment_use_model()
    holder_label = label_of(instance)
    use._default_manager.bulk_create(
        [
            use(attachment_id=pk, holder_label=holder_label, holder_id=str(instance.pk), field=field.name)
            for pk in sorted(shown - held)
        ]
    )


def attachment_use_drift(*, repair=False):
    """
    Where the uses, the rows and the libraries disagree, one sentence each: a row whose uses aren't what it shows,
    uses of a row that's gone, a row showing a file in none of its field's libraries, and a library holding files
    that isn't declared. `repair=True` sets the uses right as they're found - a file outside its libraries, and an
    undeclared library, are people's to set right.
    """
    found = []
    use = get_attachment_use_model()
    for model, field in FOLLOWED:
        if model._meta.swapped or not model._meta.managed:
            continue
        holder_label = label_of(model)
        for instance in model._default_manager.iterator():
            held = {str(pk) for pk in uses_of(instance, field.name).values_list("attachment_id", flat=True)}
            if held != _shown(instance, field):
                found.append(
                    _("%(model)s %(pk)s's %(field)s shows other attachments than its uses say.")
                    % {"model": model._meta.label, "pk": instance.pk, "field": field.name}
                )
                if repair:
                    sync_uses(instance, field)
        keys = model._default_manager.annotate(key=Cast("pk", models.CharField())).values("key")
        orphans = use._default_manager.filter(holder_label=holder_label, field=field.name).exclude(holder_id__in=keys)
        for holder_id in sorted(set(orphans.values_list("holder_id", flat=True))):
            found.append(
                _("%(model)s %(pk)s is gone, and its %(field)s's uses are still there.")
                % {"model": model._meta.label, "pk": holder_id, "field": field.name}
            )
        if repair:
            orphans.delete()
        reached = get_membership_model()._default_manager.filter(
            attachment=models.OuterRef("attachment"), library__in=field.allowed_libraries()
        )
        outside = sorted(
            use._default_manager.filter(holder_label=holder_label, field=field.name)
            .exclude(models.Exists(reached))
            .values_list("holder_id", "attachment")
        )
        for holder_id, attachment in outside:
            found.append(
                _("%(model)s %(pk)s's %(field)s shows %(attachment)s, in none of its libraries.")
                % {"model": model._meta.label, "pk": holder_id, "field": field.name, "attachment": attachment}
            )
    undeclared = (
        get_membership_model()._default_manager.exclude(library__in=list(libraries)).values_list("library", flat=True)
    )
    for key in sorted(set(undeclared)):
        found.append(_("The library %(library)s holds files, and isn't declared.") % {"library": key})
    return found
