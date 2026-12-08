"""
How a document's versions are labelled - a scheme, saying which labels are versions, how they sort, and the label a
new draft takes:

    class Policy(Document):
        versioning = SEMVER

- `INTEGER` - `1`, `2`, `3`: a whole number from 1, each draft the one after the highest.
- `SEMVER` - `MAJOR.MINOR.PATCH`, a `-prerelease` after it if any (`2.0.0-rc.1`), sorted by semantic versioning's
  precedence; each draft's label given by hand.

A project's own scheme is a `VersionScheme` - or any object with its three methods.
"""

import re

from django.core.exceptions import ValidationError

from isik._internal.translation import gettext as _


class VersionScheme:
    """A way of labelling versions - see the module."""

    def validate(self, label):
        """Raises `ValidationError` where `label` isn't one of its versions."""
        raise NotImplementedError

    def sort_key(self, label):
        """What `label` sorts by - the later the version, the higher."""
        raise NotImplementedError

    def next(self, labels):
        """The label of the draft after the versions labelled `labels`, or None where it's given by hand."""
        raise NotImplementedError


class IntegerVersions(VersionScheme):
    """`1`, `2`, `3` - each draft the one after the highest."""

    LABEL = re.compile(r"[1-9][0-9]*")

    def validate(self, label):
        if not self.LABEL.fullmatch(label):
            raise ValidationError(
                _("A version is a whole number from 1 - 1, 2, 3 - not %(label)r.") % {"label": label}, code="label"
            )

    def sort_key(self, label):
        return int(label)

    def next(self, labels):
        return str(max(map(int, labels), default=0) + 1)


class SemanticVersions(VersionScheme):
    """`MAJOR.MINOR.PATCH`, a `-prerelease` after it if any - sorted by semantic versioning's precedence."""

    NUMBER = r"0|[1-9][0-9]*"
    IDENTIFIER = rf"(?:{NUMBER}|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    LABEL = re.compile(rf"({NUMBER})\.({NUMBER})\.({NUMBER})(?:-({IDENTIFIER}(?:\.{IDENTIFIER})*))?")

    def validate(self, label):
        if not self.LABEL.fullmatch(label):
            raise ValidationError(
                _("A version is MAJOR.MINOR.PATCH, a -prerelease after it if any - 1.4.0, 2.0.0-rc.1 - not %(label)r.")
                % {"label": label},
                code="label",
            )

    def sort_key(self, label):
        major, minor, patch, prerelease = self.LABEL.fullmatch(label).groups()
        release = tuple(map(int, (major, minor, patch)))
        # A release comes after each of its prereleases.
        if prerelease is None:
            return (*release, True, ())
        # Identifiers in turn: numbers by value before words by ASCII; the longer of two running alike after.
        return (
            *release,
            False,
            tuple((False, int(each)) if each.isdigit() else (True, each) for each in prerelease.split(".")),
        )

    def next(self, labels):
        return None


INTEGER = IntegerVersions()
SEMVER = SemanticVersions()
