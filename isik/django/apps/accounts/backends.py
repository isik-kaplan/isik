"""
What deleting an account does - `ISIK['DJANGO']['ACCOUNTS']['DELETION_BACKEND']`:

- `Erase` (isik's, unless set) - the person's row goes, with everything that cascades from it and every registered
  model's rows of theirs, and the history of each of them.
- `Anonymize` - the person's row stays, a tombstone: the fields the user model's registration names set, the password
  unusable, inactive. Registered `delete=True` rows go with their history; the rest stay with their `anonymize`
  fields set, in their history too. Who did what, and when, stays - as the tombstone.

A row's history is every event model tracking its table: its model's, and a proxy's of it. The history naming the
person of a row no longer theirs - deleted before, or someone else's now - goes too: found by the event table's copy
of the key a deletion follows to them (a registered model's, unless it registers `rows=`; in `Erase`, each CASCADE
key to the user model too), wherever the history keeps that column.

A backend of the project's own is a class with `delete(user)`, called inside the deleting transaction.
"""

import uuid
from contextlib import nullcontext

import pgtrigger
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models.constants import LOOKUP_SEP
from django.db.models.deletion import Collector

from isik.django.apps.accounts.erasures import erasures
from isik.django.apps.common.db.triggers import ignore_triggers


class _EveryRow(Collector):
    """A collector holding every row a delete reaches - none deleted in bulk unseen, so each one's history is found."""

    def can_fast_delete(self, *args, **kwargs):
        return False


def _doomed(objects):
    """{model: {pk, ...}} - `objects`, and every row their delete cascades to."""
    if not objects:
        return {}
    collector = _EveryRow(using=objects[0]._state.db)
    collector.collect(objects)
    return {model: {instance.pk for instance in instances} for model, instances in collector.data.items()}


def _events_of(model):
    """Every event model of `model`'s table - its own, and each tracking a proxy of it."""
    concrete = model._meta.concrete_model
    return [
        each
        for each in apps.get_models()
        if getattr(each, "pgh_tracked_model", None) is not None
        and each.pgh_tracked_model._meta.concrete_model is concrete
    ]


def _erase(events):
    """Deletes each queryset of `events`. Every trigger stands aside: an event table is append-only."""
    with ignore_triggers():
        for each in events:
            each.delete()


def _erase_history(doomed):
    """Deletes the history of every row of `doomed`."""
    _erase(
        event_model._default_manager.filter(pgh_obj_id__in=pks)
        for model, pks in doomed.items()
        for event_model in _events_of(model)
    )


def _paths(registered):
    """(model, lookup) of each of `registered` finding the person's rows by a key - `rows=` ones name none."""
    return [(each.resolved(), each.lookup()) for each in registered if each.rows is None]


def _cascading():
    """(model, key) of each CASCADE key to the user model - a deletion of the person takes its rows."""
    user_model = get_user_model()
    return [
        (model, key.name)
        for model in apps.get_models()
        if not model._meta.proxy
        for key in model._meta.concrete_fields
        if key.related_model is user_model and key.remote_field.on_delete is models.CASCADE
    ]


def _naming(user, paths):
    """The person's events by each of `paths`, in every history of its model keeping the column its lookup starts at."""
    return [
        event_model._default_manager.filter(**{lookup: user.pk})
        for model, lookup in paths
        for event_model in _events_of(model)
        if lookup.split(LOOKUP_SEP)[0] in _field_names(event_model)
    ]


def _protections(doomed):
    """The protections refusing a delete of `doomed`'s rows - an append-only log's, say: a person's rows go anyway."""
    return [
        f"{model._meta.label}:{trigger.name}"
        for model in doomed
        for trigger in getattr(model._meta, "triggers", ())
        if isinstance(trigger, pgtrigger.Protect)
    ]


def _delete(rows):
    """Deletes `rows`, what cascades from them, and the history of all of it."""
    doomed = _doomed(list(rows))
    protections = _protections(doomed)
    # pgtrigger.ignore() naming nothing ignores every trigger - a delete's own included.
    with ignore_triggers(*protections) if protections else nullcontext():
        rows.delete()
    _erase_history(doomed)


def _set(row, fields):
    """`fields` for `row` - each a value, or f(row) for one of its own."""
    return {name: value(row) if callable(value) else value for name, value in fields.items()}


def _anonymize(user, registered):
    """Sets `registered.anonymize` on each of the person's rows, and on its history's copies of them."""
    rows = list(registered.rows_of(user))
    # The history naming them of a row no longer theirs has no tombstone to stay as.
    _erase(events.exclude(pgh_obj_id__in=[row.pk for row in rows]) for events in _naming(user, _paths([registered])))
    for row in rows:
        values = _set(row, registered.anonymize)
        type(row)._default_manager.filter(pk=row.pk).update(**values)
        _scrub_history(type(row), row.pk, values)


def _scrub_history(model, pk, values):
    with ignore_triggers():
        for event_model in _events_of(model):
            held = {name: value for name, value in values.items() if name in _field_names(event_model)}
            if held:
                event_model._default_manager.filter(pgh_obj_id=pk).update(**held)


def _field_names(model):
    return {each.name for each in model._meta.concrete_fields}


def _others(user):
    """Every registered model but the user's own."""
    label = type(user)._meta.label
    return [registered for name, registered in erasures.items() if name != label]


class Erase:
    """The person's row goes, with what cascades from it and every registered model's rows of theirs - and their
    history."""

    def delete(self, user):
        others = _others(user)
        # Before the rows go, while a lookup's joins still reach the person.
        _erase(_naming(user, [*_paths(others), *_cascading()]))
        for registered in others:
            _delete(registered.rows_of(user))
        _delete(get_user_model()._default_manager.filter(pk=user.pk))


class Anonymize:
    """The person's row stays as a tombstone; registered rows are deleted, or kept with their fields set."""

    def delete(self, user):
        for registered in _others(user):
            if registered.delete:
                _erase(_naming(user, _paths([registered])))
                _delete(registered.rows_of(user))
            elif registered.anonymize:
                _anonymize(user, registered)
        own = erasures[type(user)._meta.label]
        values = _set(user, own.anonymize)
        for name, value in values.items():
            setattr(user, name, value)
        user.set_unusable_password()
        user.deletes_at = None
        user.session_epoch = uuid.uuid4()
        # Every user model has is_active - AbstractBaseUser's True, unless it's a field of its own.
        user.is_active = False
        user.save()
        _scrub_history(type(user), user.pk, values)
