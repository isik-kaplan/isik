"""
What a person's data is, model by model - registered once, any model's, a library's included:

    from isik.django.apps.exports.registry import exported

    exported(User, secret=["totp_secret"])
    exported(Invoice, via="account__owner", label="Invoices")
    exported(Upload, files=lambda upload: [upload.file, upload.thumbnail])
    exported(Message, rows=lambda user: Message.objects.filter(sent_to=user.email))
    exported(AuditEntry, nothing=True)                      # holds nothing of the person's

Each registered model is a topic of the export: the person's rows - found by its key to the user model, the lookup
`via` names, or what `rows(user)` answers - each as a dict of its fields, with the files it holds. A field is left out
when it's secret: named in `secret`, the user model's password or session epoch, or of a SECRET_FIELDS class, or one
whose name ends in "password" - unless `fields` names it. A key to the user model is "you" where it's the person and
null where it's someone else; another key is its row's id. `serialize(row)` answers a row's dict itself instead.

isik registers its own tables itself. `isik.E036` holds every model with a key to the user model to be registered.
"""

import posixpath
from dataclasses import dataclass
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import models

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.django.apps.exports import conf


# The user model's own fields that are never a person's to read back - DeletableAccount's epoch signs their sessions.
USER_SECRETS = ("password", "session_epoch")
# Stands for the person, where a key to the user model names them.
YOU = "you"


def secret_by_kind(each):
    """Whether the field `each` holds a secret by what it is: of a SECRET_FIELDS class, or a password."""
    return isinstance(each, conf.secret_fields()) or each.name.endswith("password")


def user_secret(model, each):
    """Whether `each`, a field of `model`, is one of the user model's own secrets - USER_SECRETS."""
    return model is get_user_model() and each.name in USER_SECRETS


@dataclass(frozen=True)
class Exported:
    """One registered model. Built by `exported()`, not by hand."""

    model: str
    via: str = None
    rows: object = None
    label: str = None
    fields: tuple = None
    secret: tuple = ()
    files: object = None
    serialize: object = None
    nothing: bool = False

    def resolved(self):
        """The model registered, loaded."""
        return apps.get_model(self.model)

    @property
    def name(self):
        """Its topic's name - the JSON file's, and its files' folder: `app_label.model`, lower-cased."""
        return self.resolved()._meta.label_lower

    @property
    def heading(self):
        """What the HTML page calls its topic: `label`, else the model's plural name."""
        return str(self.label or self.resolved()._meta.verbose_name_plural)

    def lookup(self):
        """The lookup from a row of the model to the person: `via`, else its one key to the user model."""
        if self.via is not None:
            return self.via
        model = self.resolved()
        if model is get_user_model():
            return "pk"
        keys = [
            each.name
            for each in model._meta.concrete_fields
            if each.is_relation and each.related_model is get_user_model()
        ]
        if len(keys) != 1:
            raise ImproperlyConfigured(
                _("%(model)s has %(count)s keys to the user model - name the person's with via=.")
                % {"model": self.model, "count": len(keys)}
            )
        return keys[0]

    def rows_of(self, user):
        """The person's rows of the model: what `rows` answers, else those `lookup()` finds."""
        if self.rows is not None:
            return self.rows(user)
        return self.resolved()._default_manager.filter(**{self.lookup(): user.pk})

    def shown(self):
        """The fields a row's dict holds: `fields`, else every concrete field but the secret ones."""
        model = self.resolved()
        if self.fields is not None:
            return [model._meta.get_field(name) for name in self.fields]
        return [
            each
            for each in model._meta.concrete_fields
            if each.name not in self.secret and not secret_by_kind(each) and not user_secret(model, each)
        ]

    def dict_of(self, row, user):
        """`row` as its topic holds it."""
        if self.serialize is not None:
            return self.serialize(row)
        return {each.name: _value(each, row, user) for each in self.shown()}

    def files_of(self, row):
        """The files `row` holds: what `files(row)` answers, else its FileFields with a file in them."""
        found = (
            self.files(row)
            if self.files is not None
            else (
                getattr(row, each.name)
                for each in self.resolved()._meta.concrete_fields
                if isinstance(each, models.FileField)
            )
        )
        return [each for each in found if each]


def _value(each, row, user):
    if each.is_relation:
        key = getattr(row, each.attname)
        if each.related_model is get_user_model():
            return YOU if key is not None and str(key) == str(user.pk) else None
        return None if key is None else str(key)
    if isinstance(each, models.FileField):
        value = getattr(row, each.name)
        return posixpath.basename(value.name) if value else None
    return each.value_from_object(row)


# Every registered model, by "app_label.Model".
exports = {}


def exported(
    model,
    *,
    via=None,
    rows=None,
    label=None,
    fields=None,
    secret=(),
    files=None,
    serialize=None,
    nothing=False,
):
    """
    Registers `model` - a class or "app_label.Model" - as a topic of a person's export: their rows found by `via` (a
    lookup to the user, else its key to the user model) or `rows` (f(user) answering a queryset of them), headed
    `label`, each holding `fields` (else every field but the secret ones and `secret`) and the files `files(row)`
    answers (else its FileFields') - or `serialize(row)`'s dict. `nothing=True` says it holds nothing of a person's.
    Returns the `Exported`.
    """
    label_of = model if isinstance(model, str) else model._meta.label
    if via is not None and rows is not None:
        raise ImproperlyConfigured(_("%(model)s's rows are found by via or by rows, not both.") % {"model": label_of})
    registered = Exported(
        model=label_of,
        via=via,
        rows=rows,
        label=label,
        fields=None if fields is None else tuple(fields),
        secret=tuple(secret),
        files=files,
        serialize=serialize,
        nothing=nothing,
    )
    exports[label_of] = registered
    return registered


def register_isiks_own():
    """Registers isik's own apps' tables a person's rows are in, for each app installed."""
    from isik.django.apps.exports.swapping import get_export_model

    if get_export_model() is not None:
        # Their exports are what this makes - a zip doesn't hold the ones before it.
        exported(get_export_model(), nothing=True)
    if apps.is_installed("isik.django.apps.notifications.audience"):
        from isik.django.apps.notifications.audience.swapping import (
            get_device_model,
            get_inbox_item_model,
            get_subscription_model,
        )

        exported(get_subscription_model(), label=gettext_lazy("Notification preferences"))
        # actor_id and delivery_id name others' rows by text - who acted is someone else's.
        exported(
            get_inbox_item_model(),
            label=gettext_lazy("Notifications"),
            fields=[
                "id",
                "kind",
                "variant",
                "subject_label",
                "subject_id",
                "context",
                "payload",
                "read_at",
                "created_at",
            ],
        )
        # A device's push token and keys are what reaching it takes - secrets.
        exported(get_device_model(), label=gettext_lazy("Devices"), secret=["token", "p256dh", "auth"])
    if apps.is_installed("isik.django.apps.features"):
        from isik.django.apps.features.swapping import get_grant_model, get_holder_model, get_overrides_model

        if get_holder_model() is get_user_model():
            exported(get_grant_model(), via="holder", label=gettext_lazy("Features granted"))
            if get_overrides_model() is not None:
                exported(get_overrides_model(), via="holder", label=gettext_lazy("Settings"))
    if apps.is_installed("isik.django.apps.references"):
        from isik.django.apps.references.swapping import get_reference_use_model

        # Who last saved a text naming a row - the text is its own model's, exported as the project registers it.
        exported(get_reference_use_model(), nothing=True)
    claims = {
        "isik.django.apps.idempotency.by_reference": "idempotency_by_reference.IdempotencyClaim",
        "isik.django.apps.idempotency.with_body": "idempotency_with_body.IdempotencyClaimWithBody",
    }
    for app, claim in claims.items():
        if apps.is_installed(app):
            # A request's replay record, not the person's data.
            exported(claim, nothing=True)


def import_exported_module():
    """Imports `EXPORTED`, the module registering the project's models - where it's named."""
    path = conf.setting("EXPORTED")
    if path:
        import_module(path)
