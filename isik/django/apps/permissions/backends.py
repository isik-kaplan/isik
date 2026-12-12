"""
`PermissionsBackend` - the declared permissions, answered by their bare names:

    AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend", "accounts.backends.Permissions"]

    class Permissions(PermissionsBackend):
        def group_permission_names(self, user):
            ...

A person holds what they're granted and what their groups are, each with every name it requires; a request whose
`scopes(user)` narrow it - a token's - holds only those of them its scopes reach, the scopes expanded too, so a
permission only ever required can still be given to a token. A superuser is granted every one written. Nothing is
answered of an object.

Each answer is kept on the user object, under `_isik_permissions` - delete it to read them afresh.
"""

from asgiref.sync import sync_to_async
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import Permission

from isik.django.apps.permissions import conf
from isik.django.apps.permissions.rows import UNDER_SENTINEL


class PermissionsBackend(ModelBackend):
    """The declared permissions, answered by name - see the module."""

    # The PermissionVocabulary it answers by; None, ISIK['DJANGO']['PERMISSIONS']['DECLARATIONS']'s.
    vocabulary = None

    def authenticate(self, request, **kwargs):
        """Authenticates nobody: it answers permissions only."""
        return None

    def get_vocabulary(self):
        """The `PermissionVocabulary` it answers by."""
        return conf.vocabulary() if self.vocabulary is None else self.vocabulary

    def scopes(self, user):
        """
        The names a request's permissions are narrowed to - a token's scopes - or None where they aren't. An empty
        set narrows them to nothing.
        """
        return getattr(user, "token_scopes", None)

    def cache_realm(self):
        """
        Where the permissions asked about are, for the cache - a project answering in several (a schema each, say)
        gives the one asked about. None: one place.
        """
        return None

    def user_permission_names(self, user):
        """The names granted to `user` themself."""
        return set(user.user_permissions.filter(**UNDER_SENTINEL).values_list("codename", flat=True))

    def group_permission_names(self, user):
        """The names granted to `user`'s groups - `django.contrib.auth`'s; a project's own groups override it."""
        granted = super()._get_group_permissions(user).filter(**UNDER_SENTINEL)
        return set(granted.values_list("codename", flat=True))

    def _cached(self, user, key, compute):
        cache = user.__dict__.setdefault("_isik_permissions", {})
        key = (self.cache_realm(), *key)
        if key not in cache:
            cache[key] = compute()
        return cache[key]

    def _get_permissions(self, user_obj, obj, from_name):
        if not user_obj.is_active or user_obj.is_anonymous or obj is not None:
            return set()

        def granted():
            if user_obj.is_superuser:
                # The rows where it's asked - a realm's, where the project keeps one per realm.
                return set(Permission.objects.filter(**UNDER_SENTINEL).values_list("codename", flat=True))
            return getattr(self, f"{from_name}_permission_names")(user_obj)

        return self._cached(user_obj, (from_name,), granted)

    def get_all_permissions(self, user_obj, obj=None):
        """What `user_obj` holds: each name granted them or their groups, with what it requires, narrowed."""
        if not user_obj.is_active or user_obj.is_anonymous or obj is not None:
            return set()
        scopes = self.scopes(user_obj)
        # The key it's kept by: None or a frozenset, never one of the str ones the granted names are kept by.
        narrowing = None if scopes is None else frozenset(scopes)

        def held():
            vocabulary = self.get_vocabulary()
            granted = vocabulary.closure({*self.get_user_permissions(user_obj), *self.get_group_permissions(user_obj)})
            if scopes is None:
                return granted
            # Each side expanded before they meet, or a permission only ever required couldn't be given to a token.
            return granted & vocabulary.closure(scopes)

        return self._cached(user_obj, (narrowing,), held)

    def has_module_perms(self, user_obj, app_label):
        """Whether `user_obj` holds any permission about `app_label` - the `where` of its name."""
        vocabulary = self.get_vocabulary()
        return user_obj.is_active and any(
            vocabulary.module_of(name) == app_label for name in self.get_all_permissions(user_obj)
        )

    async def aget_user_permissions(self, user_obj, obj=None):
        return await sync_to_async(self.get_user_permissions)(user_obj, obj)

    async def aget_group_permissions(self, user_obj, obj=None):
        return await sync_to_async(self.get_group_permissions)(user_obj, obj)

    async def aget_all_permissions(self, user_obj, obj=None):
        return await sync_to_async(self.get_all_permissions)(user_obj, obj)

    async def ahas_perm(self, user_obj, perm, obj=None):
        return await sync_to_async(self.has_perm)(user_obj, perm, obj)

    async def ahas_module_perms(self, user_obj, app_label):
        return await sync_to_async(self.has_module_perms)(user_obj, app_label)
