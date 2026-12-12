from isik.django.apps.permissions.declarations import PermissionDeclaration, PermissionDeclarations


class Permission(PermissionDeclarations):
    NOTICES_READ_NOTICE = PermissionDeclaration("notices:read:notice", label="Read notices", delegatable=True)
    NOTICES_SEND_NOTICE = PermissionDeclaration(
        "notices:send:notice", label="Send notices", requires=("notices:read:notice",)
    )
