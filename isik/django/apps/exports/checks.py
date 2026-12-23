"""
`isik.E036` (`Check.EXPORTS`) - an export can't be written, or would leave a person's data out or a secret in: see
`export_problems()`.
"""

from datetime import timedelta

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.checks import Error, Tags
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured

from isik._internal.translation import gettext as _
from isik.django.apps.common.checks import Check, isik_check
from isik.django.apps.exports import conf
from isik.django.apps.exports.bases import AbstractDataExport
from isik.django.apps.exports.registry import exports, secret_by_kind, user_secret
from isik.django.apps.exports.swapping import get_export_model


AREA = conf.AREA


def setting_problems():
    """What's wrong with `ISIK['DJANGO']['EXPORTS']`, one sentence each."""
    configured = conf.configured()
    problems = []
    unknown = sorted(set(configured) - set(conf.KEYS))
    if unknown:
        problems.append(_("%(area)s has keys it doesn't know: %(keys)s.") % {"area": AREA, "keys": ", ".join(unknown)})
    missing = [key for key in conf.REQUIRED if configured.get(key) is None]
    if missing:
        problems.append(_("%(area)s is missing %(keys)s.") % {"area": AREA, "keys": ", ".join(missing)})
    model = get_export_model()
    if model is not None and not issubclass(model, AbstractDataExport):
        problems.append(_("%(model)s isn't an AbstractDataExport.") % {"model": model._meta.label})
    storage = configured.get("STORAGE")
    if storage is not None and storage not in settings.STORAGES:
        problems.append(
            _("%(area)s['STORAGE'] names %(alias)r, which isn't in STORAGES.") % {"area": AREA, "alias": storage}
        )
    for name in conf.PERIODS:
        problems += _period_problems(name)
    try:
        backend = conf.backend()
    except (ImportError, TypeError) as error:
        problems.append(_("%(area)s['BACKEND'] can't be made: %(error)s") % {"area": AREA, "error": error})
    else:
        if not callable(getattr(backend, "write", None)):
            problems.append(_("%(area)s['BACKEND'] has no write(export, out).") % {"area": AREA})
    try:
        conf.secret_fields()
    except ImportError as error:
        problems.append(_("%(area)s['SECRET_FIELDS'] can't be imported: %(error)s") % {"area": AREA, "error": error})
    return problems


def _period_problems(name):
    try:
        value = conf.period_hook(name)
    except ImportError as error:
        return [_("%(area)s['%(name)s'] can't be imported: %(error)s") % {"area": AREA, "name": name, "error": error}]
    # A callable is asked when it's needed, never here: it may read a row not there yet.
    if value is None or callable(value) or (isinstance(value, timedelta) and value >= timedelta(0)):
        return []
    return [
        _("%(area)s['%(name)s'] is a timedelta of none or more - or a callable answering one, or its dotted path.")
        % {"area": AREA, "name": name}
    ]


def _history(model):
    # A history table's keys are its copies of the row's - its tracked model is the one registered.
    return hasattr(model, "pgh_tracked_model")


def _registration_problems(registered):
    try:
        model = registered.resolved()
    except LookupError as error:
        return [str(error)]
    if registered.nothing or registered.serialize is not None:
        return []
    problems = []
    if registered.rows is None:
        try:
            registered.lookup()
        except ImproperlyConfigured as unusable:
            problems.append(str(unusable))
    named = [*(registered.fields or ()), *registered.secret]
    for name in named:
        try:
            model._meta.get_field(name)
        except FieldDoesNotExist:
            problems.append(
                _("%(model)s has no field %(name)s, which its exported() names.")
                % {"model": registered.model, "name": name}
            )
    if registered.fields is not None:
        # Only what it names is exported - a secret it doesn't name is out already.
        return problems
    for each in model._meta.concrete_fields:
        if each.name in registered.secret or user_secret(model, each):
            continue
        if secret_by_kind(each):
            problems.append(
                _(
                    "%(model)s.%(field)s holds a secret - name it in exported()'s secret= to leave it out, or in "
                    "fields= to export it."
                )
                % {"model": registered.model, "field": each.name}
            )
    return problems


def export_problems():
    """What would make an export fail, leave a person's data out, or put a secret in, one sentence each."""
    problems = setting_problems()
    user = get_user_model()
    if user._meta.label not in exports:
        problems.append(
            _("%(model)s isn't registered - register it with exported(%(model)s).") % {"model": user._meta.label}
        )
    for registered in exports.values():
        problems += _registration_problems(registered)
    for model in apps.get_models():
        if _history(model) or model._meta.proxy or not model._meta.managed or model._meta.label in exports:
            continue
        keys = [each.name for each in model._meta.concrete_fields if each.is_relation and each.related_model is user]
        if keys:
            problems.append(
                _(
                    "%(model)s keys to the user model (%(keys)s) and isn't registered - a person's rows there would "
                    "be left out of their export. Register it with exported(), or exported(%(model)s, nothing=True)."
                )
                % {"model": model._meta.label, "keys": ", ".join(keys)}
            )
    return problems


@isik_check(Check.EXPORTS, Tags.models)
def exports_can_work(options, **kwargs):
    """An export can't be written, or would leave data out or a secret in - see `export_problems()`."""
    hint = _("See isik.django.apps.exports.")
    return [Error(problem, hint=hint, id="isik.E036") for problem in export_problems()]
