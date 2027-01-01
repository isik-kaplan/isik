"""
Which rows' rich text names which rows - each `RichTextField(references=...)` writing its row's `ReferenceUse` rows
as the row is saved - and what naming one does: a reference's actions and what deleting what it names does.

- A save adds a use for each row the text names anew, marks one it no longer names removed, and clears that mark
  from one it names again. Uses go only with the row holding them - its delete, a cascade's included.
- After the save commits, each use due its "referenced" action - see `Reference.when` - has it run, and each one the
  text stopped naming its "no longer referenced" one, where the first ran. Each claims its use in the transaction
  it runs in, so it runs once however often the row is saved or the hook is retried; a failing one rolls its claim
  back, the others still run, and `reference_use_drift(repair=True)` runs it again. Without `act_again`, each runs
  once for a row, a field and a target, ever; with it, naming one anew runs both again.
- Deleting a row some text names, a cascade's or a queryset's delete included, does as its kind's `on_delete` says,
  once the delete's own rows are gone - a text deleted with it doesn't count.

A queryset's `update()`, and SQL of a project's own, write no uses: `reference_use_drift()` says where the uses and
the texts disagree, and `repair=True` sets them right.
"""

import logging
from collections import defaultdict

from django.apps import apps
from django.db import models, transaction
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Cast, Now
from django.db.models.signals import post_delete, post_save
from django.utils.module_loading import import_string

from isik._internal.translation import gettext as _
from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.references.swapping import get_reference_use_model
from isik.django.conf import django_setting


logger = logging.getLogger(__name__)

APP = "isik.django.apps.references"

# (model, field) for each concrete model's rich text field taking references.
FOLLOWED = []


def follow(model, field):
    """Writes `model`'s uses of references as its rows are saved and deleted - `field` being one taking them."""
    FOLLOWED.append((model, field))
    post_save.connect(_saved, sender=model)
    post_delete.connect(_deleted, sender=model)


def keeps_uses():
    """Whether the project keeps uses - `isik.django.apps.references` installed."""
    return apps.is_installed(APP)


def _saved(sender, instance, raw, **kwargs):
    # A fixture's rows are loaded as they were - their uses are repaired, not written.
    if keeps_uses() and not raw:
        for model, field in FOLLOWED:
            if model is sender:
                sync_uses(instance, field, referencing.acting_user())


def _deleted(sender, instance, **kwargs):
    if keeps_uses():
        uses_in(instance).delete()


def label_of(model_or_row):
    """The `holder_label` of a model's uses, or a row's - its concrete model's lower-case `app_label.model`."""
    return model_or_row._meta.concrete_model._meta.label_lower


def model_of(label):
    """The model a `holder_label` names - None for one no longer installed."""
    try:
        return apps.get_model(label)
    except LookupError:
        return None


def _uses():
    return get_reference_use_model()._default_manager


def uses_in(row, field_name=None, *, uses=None):
    """The uses `row` holds, removed ones too - `field_name`'s alone, when given - of `uses`, else of every use."""
    held = (uses if uses is not None else _uses().all()).filter(holder_label=label_of(row), holder_id=str(row.pk))
    return held if field_name is None else held.filter(field=field_name)


def _kinds_of(model):
    return [
        kind
        for kind, reference in referencing.references.items()
        if reference.target_model is not None and issubclass(model, reference.target_model)
    ]


def uses_of(target):
    """The uses naming `target` - of any kind naming its model - that its texts still name."""
    return _uses().filter(kind__in=_kinds_of(type(target)), target_id=str(target.pk), removed_at__isnull=True)


def holders_of(uses):
    """
    [(use, the row holding it)] for each of `uses` whose row is there - one query for each model holding them. Who may
    see a row stays the project's to say.
    """
    uses = list(uses)
    wanted = defaultdict(set)
    for use in uses:
        wanted[use.holder_label].add(use.holder_id)
    rows = {}
    for label, ids in wanted.items():
        model = model_of(label)
        # A model no longer installed holds none.
        if model is not None:
            key = model._meta.pk
            found = model._default_manager.filter(pk__in=[key.to_python(each) for each in ids])
            rows.update({(label, str(row.pk)): row for row in found})
    return [(use, rows[use.holder_label, use.holder_id]) for use in uses if (use.holder_label, use.holder_id) in rows]


def _signed_in(user):
    return str(user.pk) if user is not None and user.is_authenticated else None


def use_fields(row):
    """What the project writes on each of `row`'s uses besides - `ISIK['DJANGO']['REFERENCES']['USE_FIELDS'](row)`."""
    hook = django_setting("REFERENCES", "USE_FIELDS")
    if hook is None:
        return {}
    return dict((import_string(hook) if isinstance(hook, str) else hook)(row))


def sync_uses(row, field, user):
    """
    Writes the uses of `row`'s `field` - `user` naming what's new, with `use_fields(row)` - and, once the save
    commits, runs the actions due.
    """
    holder = {"holder_label": label_of(row), "holder_id": str(row.pk), "field": field.name}
    names = referencing.named(field, row)
    held = {(use.kind, use.target_id): use for use in _uses().filter(**holder)}
    use = get_reference_use_model()
    named_by = _signed_in(user)
    own = use_fields(row)
    _uses().bulk_create(
        [
            use(**holder, **own, kind=kind, target_id=target, named_by_id=named_by)
            for kind, target in sorted(names - set(held))
        ],
        ignore_conflicts=True,
    )
    for (kind, _target), each in held.items():
        if (kind, _target) in names and each.removed_at is not None:
            again = {"acted_at": None, "unacted_at": None} if _acts_again(kind) else {}
            _uses().filter(pk=each.pk).update(**own, removed_at=None, named_by_id=named_by, **again)
    gone = [each.pk for key, each in held.items() if key not in names and each.removed_at is None]
    _uses().filter(pk__in=gone).update(**own, removed_at=Now())
    model, pk = type(row), row.pk

    def run_actions():
        act(model, pk, field.name, user)

    transaction.on_commit(run_actions, robust=True)


def _acts_again(kind):
    reference = referencing.references.get(kind)
    return reference is not None and reference.act_again


def _due(use, reference, field, row):
    """The action `use` is due - "referenced", "no longer", or None."""
    if use.removed_at is None and use.acted_at is None and reference.due(field, row):
        return "referenced"
    if use.removed_at is not None and use.acted_at is not None and use.unacted_at is None:
        return "no longer"
    return None


def act(model, pk, field_name, user):
    """Runs the actions due for the row `pk` of `model`'s `field_name` - each once, each on its own."""
    row = model._default_manager.filter(pk=pk).first()
    if row is None:
        return []
    field = model._meta.get_field(field_name)
    ran = []
    for use in uses_in(row, field_name).filter(kind__in=list(referencing.references)):
        reference = referencing.references[use.kind]
        due = _due(use, reference, field, row)
        if due is not None and _run(use, due, reference, referencing.By(row, field, user)):
            ran.append((due, use.kind, use.target_id))
    return ran


def _run(use, due, reference, by):
    """
    Claims `use` for its `due` action and runs it, in one transaction, in the holding row's where - False where it
    wasn't due, its target isn't there, or it failed.
    """
    with referencing.targets_in(referencing.where_of(by.row)) as there:
        target = reference.resolve([use.target_id]).get(use.target_id) if there else None
        return target is not None and _claimed(use, due, reference, by, target)


def _claimed(use, due, reference, by, target):
    if due == "referenced":
        claim, method, signal = (
            {"acted_at__isnull": True, "removed_at__isnull": True},
            "acted_at",
            (
                reference.when_referenced,
                referencing.referenced,
            ),
        )
    else:
        claim, method, signal = (
            {"unacted_at__isnull": True, "removed_at__isnull": False},
            "unacted_at",
            (
                reference.when_no_longer_referenced,
                referencing.no_longer_referenced,
            ),
        )
    action, sent = signal
    try:
        with transaction.atomic():
            if not _uses().filter(pk=use.pk, **claim).update(**{method: Now()}):
                return False
            action(target, by)
            sent.send(sender=type(reference), target=target, by=by)
    except Exception:
        logger.exception("The %s action of %s for %s %s failed.", due, use.kind, use.holder_label, use.holder_id)
        return False
    return True


def _there(reference, use, row):
    with referencing.targets_in(referencing.where_of(row)) as there:
        return there and bool(reference.resolve([use.target_id]))


# Deleting what's named.


def watch_targets():
    """Has deleting a row of each kind's model do as its `on_delete` says - asked again as kinds are registered."""
    for reference in referencing.references.values():
        if reference.target_model is not None and reference.on_delete is not referencing.OnDelete.KEEP:
            post_delete.connect(
                _target_deleted, sender=reference.target_model, dispatch_uid=f"isik_references_{reference.kind}"
            )


def _target_deleted(sender, instance, **kwargs):
    # After the delete's own rows are gone - a text deleted with its target dropped its uses as it went - and inside
    # its transaction, so refusing undoes the whole delete.
    if not keeps_uses():
        return
    for kind in _kinds_of(sender):
        reference = referencing.references[kind]
        on_delete = reference.declared("on_delete")
        uses = _uses().filter(kind=kind, target_id=str(instance.pk), removed_at__isnull=True)
        if on_delete is referencing.OnDelete.REFUSE:
            if uses.exists():
                raise ProtectedError(
                    _("%(target)s is named in rich text, so it can't be deleted.") % {"target": instance}, set(uses)
                )
        elif on_delete is not referencing.OnDelete.KEEP:
            on_delete(instance, uses)


# Drift.


def _holders(holders):
    """(model, field, the rows to walk) for each followed field - of `holders`' models and rows, where given."""
    given = None
    if holders is not None:
        given = {}
        for each in holders:
            rows = each if isinstance(each, models.QuerySet) else each._default_manager.all()
            given[rows.model] = rows
    for model, field in FOLLOWED:
        if model._meta.swapped or not model._meta.managed:
            continue
        if given is None:
            yield model, field, model._default_manager.all()
        elif model in given:
            yield model, field, given[model]


def reference_use_drift(*, repair=False, limit=None, holders=None, uses=None):
    """
    Where the uses and the texts disagree, one sentence each - a row whose uses aren't what its text names, uses of
    a row that's gone, and an action due that hasn't run. `repair=True` sets each right as it's found, the actions
    run as the row's saver: nobody. `limit` stops after that many. `holders` - models, or querysets of their rows -
    are the rows walked, every followed model's unless given; `uses` - a queryset - the uses compared with them and
    called gone, every use unless given: give the uses of the rows walked, or a row's uses outside them are rewritten
    by a repair. Each row's targets are read in its where - see `referencing.where_of()`.
    """
    found = []

    def full():
        return limit is not None and len(found) >= limit

    scope = uses if uses is not None else _uses().all()
    for model, field, rows in _holders(holders):
        for row in rows.iterator():
            if full():
                return found
            held = list(uses_in(row, field.name, uses=scope))
            live = {(use.kind, use.target_id) for use in held if use.removed_at is None}
            if live != referencing.named(field, row):
                found.append(
                    _("%(model)s %(pk)s's %(field)s names other rows than its uses say.")
                    % {"model": model._meta.label, "pk": row.pk, "field": field.name}
                )
                if repair:
                    sync_uses(row, field, None)
                continue
            for use in held:
                reference = referencing.references.get(use.kind)
                due = None if reference is None else _due(use, reference, field, row)
                if due is not None and _there(reference, use, row):
                    found.append(
                        _("%(model)s %(pk)s's %(field)s has %(kind)s %(target)s's %(action)s action to run.")
                        % {
                            "model": model._meta.label,
                            "pk": row.pk,
                            "field": field.name,
                            "kind": use.kind,
                            "target": use.target_id,
                            "action": due,
                        }
                    )
                    if repair:
                        _run(use, due, reference, referencing.By(row, field, None))
        if full():
            return found
        keys = model._default_manager.annotate(key=Cast("pk", models.CharField())).values("key")
        orphans = scope.filter(holder_label=label_of(model), field=field.name).exclude(holder_id__in=keys)
        for holder_id in sorted(set(orphans.values_list("holder_id", flat=True))):
            found.append(
                _("%(model)s %(pk)s is gone, and its %(field)s's uses are still there.")
                % {"model": model._meta.label, "pk": holder_id, "field": field.name}
            )
        if repair:
            orphans.delete()
    return found
