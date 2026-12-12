"""
The permissions a project declares - each a `PermissionDeclaration`, collected by a `PermissionDeclarations`
class, read through a `PermissionVocabulary`:

    class Permission(PermissionDeclarations):
        USERS_MANAGE_USER = PermissionDeclaration(
            "users:manage:user", label=_("See and deactivate accounts"), delegatable=True
        )
        USERS_GRANT_RIGHTS = PermissionDeclaration(
            "users:grant:rights", label=_("Change what others may do"), requires=("users:manage:user",)
        )

    VOCABULARY = PermissionVocabulary(Permission.declared())

A declaration is its name - a `str`, passed to `has_perm()` and equal to the same string as a token's scope:

- `label` - what holding it lets somebody do, the row's name.
- `delegatable` - whether an application may be given it.
- `unattended` - whether it may be used while nobody is present: published for a screen to warn by, read by
  nothing here.
- `requires` - the names holding it brings with it, expanded as a permission is asked about.
- `realms` - the realms it's declared in (a database schema's kind, say), each the project's own value; None,
  every realm.

A project's own axes go on its own `PermissionDeclaration` subclass.
"""

from django.core.exceptions import ImproperlyConfigured

from isik._internal.translation import gettext as _


class PermissionDeclaration(str):
    """A permission, by its name - see the module."""

    def __new__(cls, name, *, label, delegatable=False, unattended=False, requires=(), realms=None):
        self = super().__new__(cls, name)
        self.label = label
        self.delegatable = delegatable
        self.unattended = unattended
        self.requires = tuple(requires)
        self.realms = None if realms is None else frozenset(realms)
        return self

    def __repr__(self):
        return f"<PermissionDeclaration {str(self)!r}>"


class PermissionDeclarations:
    """
    A project's permissions, each a `PermissionDeclaration` attribute - its own and those of the classes it
    subclasses.
    """

    @classmethod
    def declared(cls):
        """Each `PermissionDeclaration` it has, in the order the classes declare them."""
        found = {}
        for klass in reversed(cls.__mro__):
            for value in vars(klass).values():
                if isinstance(value, PermissionDeclaration):
                    found[str(value)] = value
        return tuple(found.values())


class PermissionVocabulary:
    """
    The declared permissions, by name - refused where a name isn't `where:action:what` (`validate_name()`), two share
    one, or one requires a name declared nowhere, or not in every realm the one requiring it is.
    """

    # auth_permission's codename column.
    MAX_LENGTH = 100

    def __init__(self, declarations):
        self.by_name = {}
        for declaration in declarations:
            if str(declaration) in self.by_name:
                raise ImproperlyConfigured(_("Two permissions are called %(name)s.") % {"name": declaration})
            self.validate_name(str(declaration))
            self.by_name[str(declaration)] = declaration
        for declaration in self.by_name.values():
            for required in declaration.requires:
                self._refuse_requiring(declaration, required)

    def _refuse_requiring(self, declaration, required):
        found = self.by_name.get(required)
        if found is None:
            raise ImproperlyConfigured(
                _("%(name)s requires %(required)s, which isn't declared.") % {"name": declaration, "required": required}
            )
        if found.realms is not None and (declaration.realms is None or not declaration.realms <= found.realms):
            raise ImproperlyConfigured(
                _("%(name)s requires %(required)s, which isn't declared in every realm %(name)s is.")
                % {"name": declaration, "required": required}
            )

    def validate_name(self, name):
        """Raises `ImproperlyConfigured` where `name` isn't `where:action:what` - three parts, none empty."""
        parts = name.split(":")
        if len(parts) != 3 or not all(parts):
            raise ImproperlyConfigured(_("%(name)r isn't where:action:what.") % {"name": name})
        if len(name) > self.MAX_LENGTH:
            raise ImproperlyConfigured(
                _("%(name)s is longer than the %(limit)s characters a permission's name may have.")
                % {"name": name, "limit": self.MAX_LENGTH}
            )

    def module_of(self, name):
        """The app `name` is about - its `where`, which `has_module_perms()` answers for."""
        return name.split(":")[0]

    def for_realm(self, realm):
        """The declarations in `realm` - those declared in it, and in every realm."""
        return tuple(
            declaration
            for declaration in self.by_name.values()
            if declaration.realms is None or realm in declaration.realms
        )

    def delegatable(self):
        """The delegatable declarations, by name."""
        return sorted(declaration for declaration in self.by_name.values() if declaration.delegatable)

    def not_delegatable(self, names):
        """Those of `names` an application may not be given, sorted - an undeclared one too: nothing hands it over."""
        delegatable = set(self.delegatable())
        return sorted(str(name) for name in names if str(name) not in delegatable)

    def closure(self, names):
        """
        `names` with every name they require, and those require, on - an undeclared name kept as it is. Expanded as
        a permission is asked about, so a stored grant stays what was granted.
        """
        expanded = [str(name) for name in names]
        # Extended as it's walked, only ever by a name it hasn't - so it ends, through a cycle too.
        for name in expanded:
            declaration = self.by_name.get(name)
            if declaration is not None:
                expanded.extend(each for each in declaration.requires if each not in expanded)
        return set(expanded)
