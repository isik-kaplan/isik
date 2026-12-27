"""`isik.E038` (`Check.TASKS`) - the tasks app can't work: see `task_problems()`."""

from django.conf import settings
from django.core.checks import Error, Tags

from isik._internal.translation import gettext as _
from isik.django.apps.common.checks import Check, isik_check
from isik.django.apps.tasks import conf
from isik.django.apps.tasks.bases import AbstractTask, AbstractTaskRun
from isik.django.apps.tasks.choices import Log
from isik.django.apps.tasks.declarations import declared
from isik.django.apps.tasks.swapping import get_run_model, get_task_model


AREA = conf.AREA


def task_problems():
    """What's wrong with `ISIK['DJANGO']['TASKS']` and the declared tasks, one sentence each."""
    configured = conf.configured()
    problems = []
    unknown = sorted(set(configured) - set(conf.KEYS))
    if unknown:
        problems.append(_("%(area)s has keys it doesn't know: %(keys)s.") % {"area": AREA, "keys": ", ".join(unknown)})
    missing = [key for key in conf.REQUIRED if configured.get(key) is None]
    if missing:
        problems.append(_("%(area)s is missing %(keys)s.") % {"area": AREA, "keys": ", ".join(missing)})
    for model, base in ((get_task_model(), AbstractTask), (get_run_model(), AbstractTaskRun)):
        if model is not None and not issubclass(model, base):
            problems.append(_("%(model)s isn't an %(base)s.") % {"model": model._meta.label, "base": base.__name__})
    undeclared = configured.get("UNDECLARED")
    if undeclared is not None and undeclared not in Log.values:
        problems.append(_("%(area)s['UNDECLARED'] is %(value)r, not a Log.") % {"area": AREA, "value": undeclared})
    storage = configured.get("STORAGE")
    if storage is not None and storage not in settings.STORAGES:
        problems.append(
            _("%(area)s['STORAGE'] names %(alias)r, which isn't in STORAGES.") % {"area": AREA, "alias": storage}
        )
    keeping_files = sorted(name for name, declaration in declared.items() if declaration.files)
    if keeping_files and storage is None:
        problems.append(
            _("%(names)s keep files, and %(area)s names no STORAGE for them.")
            % {"names": ", ".join(keeping_files), "area": AREA}
        )
    return problems


@isik_check(Check.TASKS, Tags.models)
def tasks_can_work(options, **kwargs):
    """The tasks app can't work - see `task_problems()`."""
    hint = _("See isik.django.apps.tasks.")
    return [Error(problem, hint=hint, id="isik.E038") for problem in task_problems()]
