"""
What a caller's permissions must hold - all of some names, any of them, nested as far as needed:

    from isik.django.permissions import all_of, any_of

    all_of(Permission.USERS_EXPORT_PEOPLE)
    any_of(Permission.USERS_MANAGE_USER, all_of(Permission.TEAMS_READ_TEAM, Permission.TEAMS_MANAGE_TEAM))

A member is a permission's name - a `PermissionDeclaration`, any `str`, or an Enum member whose value is one - or
another requirement. Each name is asked of the user's `has_perm()`, so it's whatever the project's authentication
backends answer. `missing(user)` is what the user lacks of it, kept the shape it was declared in: `all_of` and
`any_of` never merge, so "both of these" and "either of these" read apart.
"""

from dataclasses import dataclass
from enum import Enum

from isik._internal.translation import gettext as _


def permission_name(member):
    """`member`'s name - the string itself, or an Enum member's string value - raising where it's no name."""
    if isinstance(member, Enum) and not isinstance(member, str):
        member = member.value
    if not isinstance(member, str):
        raise TypeError(
            _("A permission is a name, or an Enum member whose value is one - not %(member)r") % {"member": member}
        )
    if not member:
        raise ValueError(_("A permission needs a name, not an empty string"))
    return member


@dataclass(frozen=True)
class Requirement:
    """All of `members` (`AllOf`) or any of them (`AnyOf`) - built by `all_of()` and `any_of()`."""

    members: tuple
    key = None
    joiner = None

    def __str__(self):
        return f" {self.joiner} ".join(
            f"({member})" if isinstance(member, Requirement) else str(member) for member in self.members
        )

    def held_by(self, user):
        """Whether `user` - signed in - holds it."""
        return user.is_authenticated and self._holds(user)

    def _held(self, member, user):
        return member._holds(user) if isinstance(member, Requirement) else user.has_perm(member)

    def missing(self, user):
        """What `user` lacks of it, as a requirement of the same shape - None where they hold it."""
        if self.held_by(user):
            return None
        return _requirement(type(self), self._missing_members(user))

    def _missing_of(self, member, user):
        if isinstance(member, Requirement):
            return member.missing(user)
        return None if user.is_authenticated and user.has_perm(member) else member

    def as_data(self):
        """
        `{"all_of": [...]}` or `{"any_of": [...]}`, each member `{"name", "title"}` or a nested requirement's own -
        the title a declaration's label, else its name.
        """
        return {
            self.key: [
                member.as_data() if isinstance(member, Requirement) else {"name": str(member), "title": title(member)}
                for member in self.members
            ]
        }


class AllOf(Requirement):
    """Every one of its members."""

    key = "all_of"
    joiner = "&"

    def _holds(self, user):
        return all(self._held(member, user) for member in self.members)

    def _missing_members(self, user):
        # Only those it lacks: one it holds isn't asked of it.
        for member in self.members:
            lacked = self._missing_of(member, user)
            if lacked is not None:
                yield lacked


class AnyOf(Requirement):
    """At least one of its members."""

    key = "any_of"
    joiner = "|"

    def _holds(self, user):
        return any(self._held(member, user) for member in self.members)

    def _missing_members(self, user):
        # It holds none, so each is lacking - a nested one as much of it as it lacks.
        for member in self.members:
            yield self._missing_of(member, user)


def _members(members, caller):
    if not members:
        raise ValueError(_("%(caller)s() needs at least one permission") % {"caller": caller})
    return [member if isinstance(member, Requirement) else permission_name(member) for member in members]


def _requirement(kind, members):
    """
    `kind` of `members`, said the shortest way it means the same: a group of one is its member, and a member of
    the same kind gives its own members - `all_of(all_of(a, b), c)` is `all_of(a, b, c)` - and a member said twice
    is said once. Where that leaves one group, it's the requirement.
    """
    flat = []
    for member in members:
        while isinstance(member, Requirement) and len(member.members) == 1:
            member = member.members[0]
        flat.extend(each for each in (member.members if type(member) is kind else (member,)) if each not in flat)
    if len(flat) == 1 and isinstance(flat[0], Requirement):
        return flat[0]
    return kind(tuple(flat))


def all_of(*members):
    """A requirement holding every one of `members`."""
    return _requirement(AllOf, _members(members, "all_of"))


def any_of(*members):
    """A requirement holding at least one of `members`."""
    return _requirement(AnyOf, _members(members, "any_of"))


def requirement_of(value):
    """
    `value` as a requirement: itself where it's one, a list or tuple all of its members, a single name that one.
    """
    if isinstance(value, Requirement):
        return value
    if isinstance(value, (list, tuple)):
        return all_of(*value)
    return all_of(value)


def title(name):
    """
    What a person reads for the permission `name` - its declaration's label where it's a `PermissionDeclaration`, or
    declared in the permissions app's `DECLARATIONS`; else the name.
    """
    label = getattr(name, "label", None)
    if label is None:
        label = _declared_label(name)
    return str(label) if label is not None else str(name)


def _declared_label(name):
    from isik.django.apps.permissions import conf

    if conf.configured().get("DECLARATIONS") is None:
        return None
    declaration = conf.vocabulary().by_name.get(str(name))
    return None if declaration is None else declaration.label
