# Permissions

`isik.django.apps.permissions` (label `isik_permissions`) - permissions declared in code, each a bare name
`where:action:what` that is also a token's scope, written into `auth_permission` after each `migrate`, and answered
by `PermissionsBackend`: what somebody is granted and what their groups are, with what each requires, narrowed to a
token's scopes.

```python
INSTALLED_APPS = [..., "django.contrib.auth", ..., "isik.django.apps.permissions"]

AUTHENTICATION_BACKENDS = ["allauth.account.auth_backends.AuthenticationBackend", "accounts.backends.Permissions"]

ISIK = {"DJANGO": {"PERMISSIONS": {"DECLARATIONS": "accounts.permissions.Permission"}}}
```

## Declaring them

```python
# accounts/permissions.py
from isik.django.apps.permissions.declarations import PermissionDeclaration, PermissionDeclarations


class Permission(PermissionDeclarations):
    USERS_MANAGE_USER = PermissionDeclaration("users:manage:user", label=_("See and deactivate accounts"), delegatable=True)
    USERS_GRANT_RIGHTS = PermissionDeclaration(
        "users:grant:rights", label=_("Change what others may do"), delegatable=True, requires=("users:manage:user",)
    )
    USERS_DELETE_USER = PermissionDeclaration(
        "users:delete:user", label=_("Delete accounts"), requires=("users:manage:user",), unattended=True
    )
```

A `PermissionDeclaration` is its name - a `str`, so `user.has_perm(Permission.USERS_MANAGE_USER)` takes it as it is, and it
equals the same string arriving as a token's scope.

| | |
|---|---|
| `label` | what holding it lets somebody do - its row's `name` |
| `delegatable` | whether an application may be given it - `False` unless set |
| `unattended` | whether it may be used while nobody is present - published for a screen to warn by; isik reads it nowhere |
| `requires` | the names holding it brings with it, expanded each time a permission is asked about - a stored grant stays what was granted |
| `realms` | the realms it's declared in - each a value of the project's own (a schema's kind, say); `None`, every realm |

A project's own axes go on its own `PermissionDeclaration` subclass, and what it asks of them on its own `PermissionVocabulary`
subclass - a vocabulary keeps each declaration as it's given.

`PermissionDeclarations.declared()` is each `PermissionDeclaration` a class has, its bases' too, in the order they're declared - one
redeclared by name keeps the subclass's.

## The vocabulary

`PermissionVocabulary(Permission.declared())` - the declarations by name, `by_name`. It raises `ImproperlyConfigured` where a
name isn't three non-empty parts split by `:` or is longer than `auth_permission.codename`'s 100 characters, two
share a name, or one requires a name declared nowhere - or declared in fewer realms than the one requiring it.

| | |
|---|---|
| `closure(names)` | `names` with every name they require, on and on; an undeclared name kept as it is |
| `delegatable()` | the delegatable declarations, sorted |
| `not_delegatable(names)` | those of `names` an application may not be given, sorted - an undeclared one too |
| `for_realm(realm)` | the declarations in `realm` - declared in it, or everywhere |
| `module_of(name)` | the app a name is about - its `where` |
| `validate_name(name)` | raises where `name` isn't `where:action:what` |

Another name format is a subclass overriding `validate_name()` and `module_of()` together.

## Their rows

Each permission is an `auth_permission` row under `auth.Permission`'s own content type - the sentinel, standing in for
the model none of them is about - its codename the name, its `name` the label. Installed, the app:

- stops Django writing its own permissions - an add, change, delete and view one for every model - raising
  `ImproperlyConfigured` where there's no receiver to stop: `django.contrib.auth` goes before it in `INSTALLED_APPS`;
- writes the declared ones after each `migrate`: a row for each one without, the label where it changed - only the
  label - and the rows under the sentinel no longer declared deleted, Django's own four for `auth.Permission` among
  them the first time. Rows under any other content type are left alone.

A project wiring it in its own `AppConfig.ready()` - writing each realm's in its own schema, say - leaves the app out
and calls the functions in `isik.django.apps.permissions.rows`:

| | |
|---|---|
| `disconnect_default_permissions()` | stops Django's own; a second call passes |
| `sync_permissions(declarations, *, ignore=nullcontext, using="default")` | writes `declarations`, deleting the stale rows inside `ignore()` |
| `rows_named(names)` | the rows of `names`, to grant them to a person or a group |
| `names_of(grants)` | the names of `grants` - `user.user_permissions`, `group.permissions` - sorted |

A trigger refusing a permission row's delete is let past with `ignore` - `DELETING_STALE`, for the app.

## `PermissionsBackend`

```python
class Permissions(PermissionsBackend):
    def group_permission_names(self, user):
        groups = UserGroup.objects.filter(user=user).values("group")
        given = GroupPermission.objects.filter(group__in=groups).values("permission")
        return set(Permission.objects.filter(pk__in=given).values_list("codename", flat=True))
```

It authenticates nobody - it answers permissions, beside the backend that signs people in.

| | |
|---|---|
| `vocabulary` | the `PermissionVocabulary` it answers by - `DECLARATIONS`' unless set |
| `user_permission_names(user)` | the names granted to the person themself |
| `group_permission_names(user)` | the names granted to their groups - `django.contrib.auth`'s groups unless overridden |
| `scopes(user)` | the names a request is narrowed to - `user.token_scopes`, set by a token's authenticator; `None`, not narrowed, and an empty set, narrowed to nothing |
| `cache_realm()` | where a permission is being asked - a schema, say - kept apart in the cache; `None` unless overridden |

What somebody holds is the closure of what they and their groups are granted; where `scopes(user)` narrows it, that
meets the closure of the scopes - each expanded first, so a permission only ever required can still reach a token.
A superuser is granted every row under the sentinel. An inactive or anonymous user holds nothing, and nothing is
answered of an object. `has_module_perms(user, "users")` is whether they hold anything `module_of()` says is about
`users`.

The rows are read once per user object, per realm - and what they hold once per realm and narrowing. Both are kept on
the user object under `_isik_permissions`; `del user._isik_permissions` reads them afresh.

A session keeps the dotted path of the backend that signed its person in, and Django signs out a session whose path is
no longer in `AUTHENTICATION_BACKENDS` - so swapping a backend for one at another path signs everybody out. A project
whose own permission backend becomes a `PermissionsBackend` subclass keeps it where it is.

## Settings - `ISIK['DJANGO']['PERMISSIONS']`

| key | | default |
|---|---|---|
| `DECLARATIONS` | the project's `PermissionDeclarations` class, or its dotted path | none - the app needs one |
| `DELETING_STALE` | `f()` -> a context manager entered around deleting the stale rows, or its dotted path | enters nothing |

`isik.E034` (`Check.PERMISSIONS`) refuses a key the app doesn't know, a path that can't be imported, and declarations
that can't be a vocabulary.
