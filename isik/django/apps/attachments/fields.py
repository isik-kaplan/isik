"""
The fields showing attachments - `AttachmentField`, a protected key to one, and `RichTextField(libraries=...)`,
whose images show them - each saying which libraries its files come from, and where its uploads go:

    logo = AttachmentField(libraries=[BRAND], storage="public", null=True)
    body = RichTextField(libraries=[LEGAL, SHARED])

- `libraries` - the libraries a file it shows is in, one at least: a list of them, or `EVERY_LIBRARY`.
- `storage` - the `settings.STORAGES` alias its uploads go to, `"default"` unless given, and `upload_to` - where in
  it: a directory each file gets one of its own id in (`attachments`), or `upload_to(attachment, name)`.
- `storages` - the storages a file it shows may be in: unset, any - a file it shows is shown where it is - else its
  own storage and these.

Each writes its row's uses as the row is saved, and refuses at `full_clean()` a file outside its libraries or its
storages. Neither shapes the column, so none is written to a migration.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.migrations.state import StateApps
from django.utils.functional import cached_property

from isik._internal.translation import gettext as _
from isik.django.apps.attachments.libraries import EVERY_LIBRARY, keys_of
from isik.django.apps.attachments.swapping import ATTACHMENT_MODEL, model_name


# What each field showing attachments takes, beside its own - none shaping its column.
OPTIONS = ("libraries", "storage", "upload_to", "storages")


class ShowsAttachments:
    """What a field showing attachments does - see the module."""

    def hold(self, *, libraries, storage, upload_to, storages):
        from isik.django.apps.attachments.files import UPLOAD_TO

        self.libraries = libraries
        self.storage = storage
        self.upload_to = UPLOAD_TO if upload_to is None else upload_to
        self.storages = None if storages is None else {storage, *storages}

    def allowed_libraries(self):
        """The keys of the libraries a file it shows is in."""
        return keys_of(self.libraries)

    def shown(self, instance):
        """The ids of the attachments `instance` shows through it."""
        raise NotImplementedError

    def follow_uses(self, cls):
        # A model a migration's state renders is the model as that migration saw it - its rows are the real model's.
        if not cls._meta.abstract and not isinstance(cls._meta.apps, StateApps):
            from isik.django.apps.attachments.uses import follow

            follow(cls, self)

    def store(self, file, *, libraries, name=None, alt="", content_type=None, by=None):
        """
        The attachment holding `file`, uploaded through it - `store_attachment()` into its storage at its
        `upload_to`, refused into a library it shows none of.
        """
        from isik.django.apps.attachments.files import store_attachment

        outside = sorted(keys_of(libraries) - self.allowed_libraries())
        if outside:
            raise ValidationError(
                _("%(field)s shows files of %(allowed)s - not %(libraries)s.")
                % {
                    "field": self.name,
                    "allowed": ", ".join(sorted(self.allowed_libraries())),
                    "libraries": ", ".join(outside),
                },
                code="library",
            )
        return store_attachment(
            file,
            libraries=libraries,
            name=name,
            alt=alt,
            content_type=content_type,
            storage=self.storage,
            upload_to=self.upload_to,
            by=by,
        )

    def refuse_outside(self, ids):
        """Raises `ValidationError` for each of `ids` naming no attachment, or one outside its libraries or storages."""
        from isik.django.apps.attachments.uses import attachment_problems

        problems = attachment_problems(ids, self.allowed_libraries(), self.storages)
        if problems:
            raise ValidationError(problems, code="attachment")


class AttachmentField(ShowsAttachments, models.ForeignKey):
    """A key to an attachment, protected - one a row shows can't be deleted - writing the row's use of it."""

    def __init__(self, *, libraries=EVERY_LIBRARY, storage="default", upload_to=None, storages=None, **kwargs):
        self.hold(libraries=libraries, storage=storage, upload_to=upload_to, storages=storages)
        kwargs["to"] = model_name(ATTACHMENT_MODEL)
        kwargs["on_delete"] = models.PROTECT
        kwargs.setdefault("related_name", "+")
        super().__init__(**kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        kwargs.pop("on_delete")
        return name, path, args, kwargs

    def contribute_to_class(self, cls, name, *args, **kwargs):
        super().contribute_to_class(cls, name, *args, **kwargs)
        self.follow_uses(cls)

    def shown(self, instance):
        value = getattr(instance, self.attname)
        return set() if value is None else {value}

    @cached_property
    def validators(self):
        return [*super().validators, self._shown_from_its_libraries]

    def _shown_from_its_libraries(self, value):
        self.refuse_outside([value])
