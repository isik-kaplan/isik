"""
A refused request told which permissions it lacks - where the project lets that caller know.
"""

from rest_framework.exceptions import PermissionDenied

from isik.django.conf import django_setting
from isik.django.drf.permissions import required_by


def shows_missing(request, view):
    """
    Whether `request` may be told what it lacks: `ISIK['DJANGO']['DRF']['SHOWS_MISSING_PERMISSIONS']`, an
    f(request, view) -> bool or its dotted path, answers. Unset, nobody is.
    """
    from django.utils.module_loading import import_string

    hook = django_setting("DRF", "SHOWS_MISSING_PERMISSIONS")
    if hook is None:
        return False
    if isinstance(hook, str):
        hook = import_string(hook)
    return bool(hook(request, view))


class MissingPermissionsMixin:
    """
    A request its permission checks refuse is answered with what it lacks, beside the refusal's `detail` and `code`
    - where `shows_missing()` says the caller may know:

        403  {"detail": "...", "code": "permission_denied",
              "missing": {"any_of": [{"name": "users:manage:user", "title": "See and deactivate accounts"},
                                     {"all_of": [{"name": "teams:read:team", "title": "..."}, ...]}]}}

    `missing` keeps the shape the permissions were declared in (`required_by()`): `&` is `all_of`, `|` `any_of`,
    and an `all_of` names only those the caller lacks. A check requiring no permission - an owner's, an action's -
    refuses with no `missing`, and so does one whose permissions the caller holds, refused for something else.
    """

    # Per request: the permission check that refused it, if one did.
    refused_permission = None

    def check_permissions(self, request):
        # DRF's own loop, keeping which check refused.
        for permission in self.get_permissions():
            if not permission.has_permission(request, self):
                self.refused_permission = permission
                self.permission_denied(
                    request, message=getattr(permission, "message", None), code=getattr(permission, "code", None)
                )

    def check_object_permissions(self, request, obj):
        for permission in self.get_permissions():
            if not permission.has_object_permission(request, self, obj):
                self.refused_permission = permission
                self.permission_denied(
                    request, message=getattr(permission, "message", None), code=getattr(permission, "code", None)
                )

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if isinstance(exc, PermissionDenied) and self.refused_permission is not None:
            required = required_by(self.refused_permission, self)
            missing = None if required is None else required.missing(self.request.user)
            if missing is not None and shows_missing(self.request, self):
                response.data["missing"] = missing.as_data()
        return response
