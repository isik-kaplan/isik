"""
The permissions app's system check - `isik.E034` (`Check.PERMISSIONS`): a setting the app can't read, or declarations
that can't be a vocabulary.
"""

from django.core.checks import Error, Tags
from django.core.exceptions import ImproperlyConfigured

from isik._internal.translation import gettext as _
from isik.django.apps.common.checks import Check, isik_check
from isik.django.apps.permissions import conf


def setting_problems():
    """The problems with `ISIK['DJANGO']['PERMISSIONS']`."""
    problems = []
    unknown = sorted(set(conf.configured()) - set(conf.KEYS))
    if unknown:
        problems.append(
            _("ISIK['DJANGO']['PERMISSIONS'] has keys it doesn't know: %(keys)s.") % {"keys": ", ".join(unknown)}
        )
    try:
        conf.setting("DELETING_STALE")
    except ImportError as error:
        problems.append(
            _("ISIK['DJANGO']['PERMISSIONS']['DELETING_STALE'] can't be imported - %(error)s.") % {"error": error}
        )
    try:
        conf.vocabulary()
    except ImproperlyConfigured as error:
        problems.append(str(error))
    return problems


@isik_check(Check.PERMISSIONS, Tags.models)
def permissions_can_work(options, **kwargs):
    """The declared permissions, and what reads them - see `setting_problems()`."""
    hint = _("See isik.django.apps.permissions.")
    return [Error(problem, hint=hint, id="isik.E034") for problem in setting_problems()]
