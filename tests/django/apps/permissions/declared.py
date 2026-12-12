"""PermissionDeclarations for the tests - a project's own, named by ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS']."""

from contextlib import contextmanager

from isik.django.apps.permissions.declarations import PermissionDeclaration, PermissionDeclarations


class Permission(PermissionDeclarations):
    WIDGETS_SEE_WIDGET = PermissionDeclaration("widgets:see:widget", label="See widgets", delegatable=True)
    WIDGETS_EDIT_WIDGET = PermissionDeclaration(
        "widgets:edit:widget", label="Edit widgets", delegatable=True, requires=("widgets:see:widget",)
    )
    SITE_MANAGE_SETTINGS = PermissionDeclaration(
        "site:manage:settings", label="Change the site's settings", unattended=True
    )


DELETED = []


@contextmanager
def deleting():
    DELETED.append("entered")
    yield
    DELETED.append("left")


NOT_DECLARATIONS = object()


class Broken(PermissionDeclarations):
    A = PermissionDeclaration("a:a:a", label="A", requires=("b:b:b",))
