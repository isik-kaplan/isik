"""
The fields showing attachments - `AttachmentField`, a protected key to one, and
`RichTextField(attachment_libraries=...)`, whose images show them - each saying which libraries its files come from,
and where its uploads go:

    logo = AttachmentField(attachment_libraries=[BRAND], attachment_storage="public", null=True)
    body = RichTextField(attachment_libraries=[LEGAL, SHARED])

- `attachment_libraries` - the libraries a file it shows is in, one at least: a list of them, or `EVERY_LIBRARY`.
- `attachment_storage` - the `settings.STORAGES` alias its uploads go to, `"default"` unless given, and
  `attachment_upload_to` - where in it: a directory each file gets one of its own id in (`attachments`), or
  `attachment_upload_to(attachment, name)`.
- `attachment_storages` - the storages a file it shows may be in: unset, any - a file it shows is shown where it
  is - else its own storage and these.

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


class ShowsAttachments:
    """What a field showing attachments does - see the module."""

    def hold(self, *, attachment_libraries, attachment_storage, attachment_upload_to, attachment_storages):
        from isik.django.apps.attachments.files import UPLOAD_TO

        self.attachment_libraries = attachment_libraries
        self.attachment_storage = attachment_storage
        self.attachment_upload_to = UPLOAD_TO if attachment_upload_to is None else attachment_upload_to
        self.attachment_storages = None if attachment_storages is None else {attachment_storage, *attachment_storages}

    def allowed_libraries(self):
        """The keys of the libraries a file it shows is in."""
        return keys_of(self.attachment_libraries)

    def shown(self, instance):
        """The ids of the attachments `instance` shows through it."""
        raise NotImplementedError

    def follow_uses(self, cls):
        # A model a migration's state renders is the model as that migration saw it - its rows are the real model's.
        if not cls._meta.abstract and not isinstance(cls._meta.apps, StateApps):
            from isik.django.apps.attachments.uses import follow

            follow(cls, self)

    def store(self, file, *, attachment_libraries, name=None, alt="", content_type=None, by=None):
        """
        The attachment holding `file`, uploaded through it into `attachment_libraries` - `store_attachment()` into
        its storage at its `attachment_upload_to`, refused into a library it shows none of.
        """
        from isik.django.apps.attachments.files import store_attachment

        outside = sorted(keys_of(attachment_libraries) - self.allowed_libraries())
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
            libraries=attachment_libraries,
            name=name,
            alt=alt,
            content_type=content_type,
            storage=self.attachment_storage,
            upload_to=self.attachment_upload_to,
            by=by,
        )

    def refuse_outside(self, ids):
        """Raises `ValidationError` for each of `ids` naming no attachment, or one outside its libraries or storages."""
        from isik.django.apps.attachments.uses import attachment_problems

        problems = attachment_problems(ids, self.allowed_libraries(), self.attachment_storages)
        if problems:
            raise ValidationError([ValidationError(each, code="attachment") for each in problems])


class AttachmentField(ShowsAttachments, models.ForeignKey):
    """A key to an attachment, protected - one a row shows can't be deleted - writing the row's use of it."""

    def __init__(
        self,
        *,
        attachment_libraries=EVERY_LIBRARY,
        attachment_storage="default",
        attachment_upload_to=None,
        attachment_storages=None,
        **kwargs,
    ):
        self.hold(
            attachment_libraries=attachment_libraries,
            attachment_storage=attachment_storage,
            attachment_upload_to=attachment_upload_to,
            attachment_storages=attachment_storages,
        )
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
