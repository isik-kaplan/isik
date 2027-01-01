"""
The attachments over REST - `AttachmentViewSet`, which a project routes, and subclasses to say who may see them:

    router.register("attachments", AttachmentViewSet, basename="attachment")

    GET    attachments/                       ?library=legal  ?content_type=image/png | image/*  ?unused=true
    POST   attachments/                       multipart: file, libraries, name, alt, field
    GET    attachments/{id}/                  with what shows it
    PATCH  attachments/{id}/                  {"name": ...} | {"alt": ...}; If-Match its ETag
    DELETE attachments/{id}/                  only while nothing shows it; If-Match its ETag
    POST   attachments/{id}/add-library/      {"library": key}
    POST   attachments/{id}/remove-library/   {"library": key}

Each library's rules hold, and its permission is asked of the caller: a refused permission is a 403, a refused rule
a 400, `{"detail", "code"}`, saying which. An upload naming a `field` (`"app_label.Model.field"`, one showing
attachments) goes where that field puts its uploads, in its libraries alone; one naming none goes to the view's
`storage` at its `upload_to`. Who may use it is `permission_classes` - Django's `is_staff` (DRF's `IsAdminUser`)
unless the project sets its own.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from isik._internal.translation import gettext as _
from isik._internal.translation import gettext_lazy
from isik.common.utils.exemptions import makes_own_exemptions
from isik.django.apps.attachments import files
from isik.django.apps.attachments.libraries import libraries as declared
from isik.django.apps.attachments.swapping import get_attachment_model
from isik.django.apps.attachments.uses import FOLLOWED, model_of
from isik.django.apps.idempotency.drf import IdempotencyMixin
from isik.django.drf.error_handling import refusal
from isik.django.drf.viewsets.base import BaseViewSet
from isik.django.drf.viewsets.preconditions import NoPrecondition, PreconditionMixin
from isik.django.drf.viewsets.schema_generation import none_during_schema_generation
from isik.django.drf.viewsets.swapped import SwappedModel


@makes_own_exemptions
def _own_exemptions():
    # isik's own, recorded at this line and left out of a project's listing and budgets.
    return NoPrecondition(
        reason="has a library hold the file or let it go - the state it names, so two people racing agree"
    )


_EXEMPT = _own_exemptions()


def _refused(error):
    """A Django `ValidationError` from what's done to an attachment, as a 400 - its message and its code."""
    raise refusal(" ".join(error.messages), code=error.code, status=400) from error


def _declared(key):
    if key not in declared:
        raise ValidationError(_("No library called %(key)s is declared.") % {"key": key})
    return key


def _label_shown(label):
    # Its model's label, as it's written - the stored lower-case one where the model is gone.
    model = model_of(label)
    return label if model is None else model._meta.label


class AttachmentUseSerializer(serializers.Serializer):
    model = serializers.CharField(help_text=gettext_lazy("The model of the row showing it - app_label.Model."))
    id = serializers.CharField(help_text=gettext_lazy("The primary key of the row showing it."))
    field = serializers.CharField(help_text=gettext_lazy("The field showing it."))


class AttachmentSerializer(serializers.Serializer):
    id = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True, help_text=gettext_lazy("Its file name."))
    alt = serializers.CharField(read_only=True, help_text=gettext_lazy("Its alt text."))
    content_type = serializers.CharField(read_only=True)
    size = serializers.IntegerField(read_only=True, help_text=gettext_lazy("Its size in bytes."))
    url = serializers.CharField(read_only=True, help_text=gettext_lazy("Where its storage serves it."))
    libraries = serializers.ListField(
        child=serializers.CharField(), read_only=True, help_text=gettext_lazy("The libraries holding it.")
    )
    unused_since = serializers.DateTimeField(
        read_only=True,
        allow_null=True,
        help_text=gettext_lazy("Since when nothing shows it - null while something does."),
    )
    created_at = serializers.DateTimeField(read_only=True)
    uses = AttachmentUseSerializer(
        many=True, read_only=True, help_text=gettext_lazy("What shows it - in a detail alone.")
    )

    def to_representation(self, attachment):
        represented = {
            "id": str(attachment.pk),
            "name": attachment.name,
            "alt": attachment.alt,
            "content_type": attachment.content_type,
            "size": attachment.size,
            "url": attachment.url,
            "libraries": sorted(each.library for each in attachment.memberships.all()),
            "unused_since": attachment.unused_since,
            "created_at": attachment.created_at,
        }
        if self.context.get("with_uses"):
            represented["uses"] = [
                {"model": _label_shown(use.holder_label), "id": use.holder_id, "field": use.field}
                for use in attachment.uses.order_by("holder_id", "field")
            ]
        return super().to_representation(represented)


class AttachmentUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    libraries = serializers.ListField(
        child=serializers.CharField(validators=[_declared]),
        allow_empty=True,
        help_text=gettext_lazy("The libraries to hold it."),
    )
    name = serializers.CharField(required=False, help_text=gettext_lazy("Its name - the file's unless given."))
    alt = serializers.CharField(required=False, allow_blank=True, default="")
    field = serializers.CharField(
        required=False,
        help_text=gettext_lazy("The field it's uploaded for, app_label.Model.field - where it's stored."),
    )

    def validate_field(self, value):
        fields = {f"{model._meta.label}.{field.name}": field for model, field in FOLLOWED}
        if value not in fields:
            raise ValidationError(_("%(field)s is no field showing attachments.") % {"field": value})
        return fields[value]


class AttachmentChangeSerializer(serializers.Serializer):
    name = serializers.CharField(required=False, help_text=gettext_lazy("Its new name."))
    alt = serializers.CharField(required=False, allow_blank=True, help_text=gettext_lazy("Its new alt text."))


class AttachmentLibrarySerializer(serializers.Serializer):
    library = serializers.CharField(validators=[_declared], help_text=gettext_lazy("A declared library's key."))


class AttachmentViewSet(
    IdempotencyMixin, PreconditionMixin, BaseViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin
):
    """The attachments, each with the libraries holding it - and, one at a time, what shows it."""

    model = SwappedModel(get_attachment_model)
    permission_classes = [IsAdminUser]
    serializer_class = AttachmentSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    precondition_exempt_actions = {"add_library": _EXEMPT, "remove_library": _EXEMPT}
    # Where an upload naming no field goes - a STORAGES alias, and a directory or upload_to(attachment, name).
    storage = "default"
    upload_to = files.UPLOAD_TO

    @none_during_schema_generation
    def get_queryset(self):
        attachments = get_attachment_model()._default_manager.prefetch_related("memberships").order_by("-created_at")
        query = self.request.query_params
        if "library" in query:
            attachments = attachments.filter(memberships__library=query["library"])
        content_type = query.get("content_type")
        if content_type is not None and content_type.endswith("/*"):
            attachments = attachments.filter(content_type__startswith=content_type[:-1])
        elif content_type is not None:
            attachments = attachments.filter(content_type=content_type)
        if "unused" in query:
            attachments = attachments.filter(unused_since__isnull=query["unused"] not in ("true", "1"))
        return attachments

    def _answer(self, attachment, status_code=status.HTTP_200_OK):
        attachment = self.get_queryset().get(pk=attachment.pk)
        return Response(
            self.get_serializer(attachment, context={**self.get_serializer_context(), "with_uses": True}).data,
            status=status_code,
        )

    def retrieve(self, request, *args, **kwargs):
        """One attachment, with what shows it."""
        return self._answer(self.get_object())

    @extend_schema(request=AttachmentUploadSerializer)
    def create(self, request, *args, **kwargs):
        """Uploads a file into libraries - where `field` puts its uploads, given one."""
        given = AttachmentUploadSerializer(data=request.data)
        given.is_valid(raise_exception=True)
        data = given.validated_data
        options = {"name": data.get("name"), "alt": data["alt"], "by": request.user}
        try:
            if "field" in data:
                attachment = data["field"].store(data["file"], attachment_libraries=data["libraries"], **options)
            else:
                attachment = files.store_attachment(
                    data["file"],
                    libraries=data["libraries"],
                    storage=self.storage,
                    upload_to=self.upload_to,
                    **options,
                )
        except DjangoValidationError as error:
            _refused(error)
        return self._answer(attachment, status.HTTP_201_CREATED)

    @extend_schema(request=AttachmentChangeSerializer)
    def partial_update(self, request, *args, **kwargs):
        """Renames the attachment - `name` - or gives it new alt text - `alt`."""
        attachment = self.get_object()
        given = AttachmentChangeSerializer(data=request.data)
        given.is_valid(raise_exception=True)
        try:
            if "name" in given.validated_data:
                files.rename_attachment(attachment, given.validated_data["name"], by=request.user)
            if "alt" in given.validated_data:
                attachment.alt = given.validated_data["alt"]
                attachment.save(update_fields=["alt"])
        except DjangoValidationError as error:
            _refused(error)
        return self._answer(attachment)

    def destroy(self, request, *args, **kwargs):
        """Deletes the attachment and its bytes - refused while anything shows it."""
        try:
            files.delete_attachment(self.get_object(), by=request.user)
        except DjangoValidationError as error:
            _refused(error)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _library_change(self, change):
        attachment = self.get_object()
        given = AttachmentLibrarySerializer(data=self.request.data)
        given.is_valid(raise_exception=True)
        try:
            change(attachment, given.validated_data["library"], by=self.request.user)
        except DjangoValidationError as error:
            _refused(error)
        return self._answer(attachment)

    @extend_schema(request=AttachmentLibrarySerializer)
    @action(detail=True, methods=["post"], url_path="add-library")
    def add_library(self, request, *args, **kwargs):
        """Has a library hold the attachment too."""
        return self._library_change(files.add_to_library)

    @extend_schema(request=AttachmentLibrarySerializer)
    @action(detail=True, methods=["post"], url_path="remove-library")
    def remove_library(self, request, *args, **kwargs):
        """Takes the attachment out of a library - refused while something reaches it through that library alone."""
        return self._library_change(files.remove_from_library)
