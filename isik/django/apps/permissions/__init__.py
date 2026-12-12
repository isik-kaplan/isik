"""
Permissions declared in code - `PermissionDeclaration`s collected by a `PermissionDeclarations` class, read through
a `PermissionVocabulary` - written into `auth_permission` after each `migrate`, and answered by `PermissionsBackend`.
Each name is a bare `where:action:what`, the same string a token's scope is.
"""
