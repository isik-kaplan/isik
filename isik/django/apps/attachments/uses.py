"""
Which rows' rich text shows which attachments - each `RichTextField(attachments=True)` writing its row's
`AttachmentUse` rows as the row is saved, and removing them as it's deleted, a cascade's deletes included.

A queryset's `update()` or `delete()`, and SQL of a project's own, write no uses; `attachment_use_drift()` says
where the uses and the documents disagree, and `repair=True` sets each right.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Cast
from django.db.models.signals import post_delete, post_save

from isik._internal.translation import gettext as _
from isik.django.apps.attachments.swapping import get_attachment_model, get_attachment_use_model


# (model, field) for each concrete model's RichTextField(attachments=True).
FOLLOWED = []


def follow(model, field):
    """Writes `model`'s uses of attachments as its rows are saved and deleted - `field` being one showing them."""
    FOLLOWED.append((model, field))
    label = f"{model.__module__}.{model.__qualname__}"

    def saved(sender, instance, **kwargs):
        sync_uses(instance, field)

    def deleted(sender, instance, **kwargs):
        uses_of(instance).delete()

    post_save.connect(saved, sender=model, weak=False, dispatch_uid=f"isik_attachment_uses:{label}.{field.name}")
    post_delete.connect(deleted, sender=model, weak=False, dispatch_uid=f"isik_attachment_uses:{label}")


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


def missing_attachments(ids):
    """The ids of `ids` naming no attachment, as given."""
    normalized, invalid = _normalized(ids)
    found = {
        str(pk)
        for pk in get_attachment_model()._default_manager.filter(pk__in=list(normalized)).values_list("pk", flat=True)
    }
    return sorted(invalid + [given for key, given in normalized.items() if key not in found])


def _type_of(model_or_instance):
    # Here rather than at import: a model declaring a field showing attachments imports this module as it's built.
    from django.contrib.contenttypes.models import ContentType

    return ContentType.objects.get_for_model(model_or_instance)


def uses_of(instance, field_name=None):
    """The uses of attachments `instance`'s rich text writes - `field_name`'s alone, when given."""
    uses = get_attachment_use_model()._default_manager.filter(
        holder_type=_type_of(instance), holder_id=str(instance.pk)
    )
    return uses if field_name is None else uses.filter(field=field_name)


def _shown(instance, field):
    value = getattr(instance, field.attname)
    return set(_normalized(field.references(value, "attachment"))[0]) if value is not None else set()


def sync_uses(instance, field):
    """Writes the uses of `instance`'s `field` - one per attachment its document shows, none else."""
    shown = _shown(instance, field)
    uses = uses_of(instance, field.name)
    uses.exclude(attachment_id__in=shown).delete()
    held = {str(pk) for pk in uses.values_list("attachment_id", flat=True)}
    use = get_attachment_use_model()
    holder_type = _type_of(instance)
    use._default_manager.bulk_create(
        [
            use(attachment_id=pk, holder_type=holder_type, holder_id=str(instance.pk), field=field.name)
            for pk in sorted(shown - held)
        ]
    )


def attachment_use_drift(*, repair=False):
    """
    Where the uses and the documents disagree, one sentence each: a row whose uses aren't what its text shows, and
    uses of a row that's gone. `repair=True` sets each right as it's found.
    """
    found = []
    use = get_attachment_use_model()
    for model, field in FOLLOWED:
        if model._meta.swapped or not model._meta.managed:
            continue
        holder_type = _type_of(model)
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
        orphans = use._default_manager.filter(holder_type=holder_type, field=field.name).exclude(holder_id__in=keys)
        for holder_id in sorted(set(orphans.values_list("holder_id", flat=True))):
            found.append(
                _("%(model)s %(pk)s is gone, and its %(field)s's uses are still there.")
                % {"model": model._meta.label, "pk": holder_id, "field": field.name}
            )
        if repair:
            orphans.delete()
    return found
