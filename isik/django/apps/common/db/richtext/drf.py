"""
`RichTextSerializerField` - a rich text value in a serializer, refused as its model field's `validate()` refuses it -
`RichTextModelSerializerMixin`, giving every `RichTextField` of a `ModelSerializer`'s model one, and
`RichTextVariablesField`, the variables of a row's rich text, and `RichTextReferencesField`, its references as the
asking user sees them:

    class PageSerializer(RichTextModelSerializerMixin, BaseModelSerializer):
        variables = RichTextVariablesField("body")
        references = RichTextReferencesField("body")

        class Meta:
            model = Page
            fields = ["id", "body", "variables", "references"]

A field taking references refuses naming a row the asking user may not find - a 400 on the field, each refusal
`{"message", "code", "kind", "id"}` - writes each reference's text from its row, and gives each reader a document
whose references read as `RichTextReferencesField` gives them: a hidden one's text never leaves the server.
"""

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.serializers import ModelSerializer

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.common.db.richtext.fields import RichTextField


def refused_items(refused):
    """A Django `ValidationError` as a serializer's - a reference's refusal `{"message", "code", "kind", "id"}`."""
    items = []
    for error in refused.error_list:
        # Formatted by its params, as Django formats it.
        message = next(iter(error))
        params = error.params or {}
        if "kind" in params:
            named = {key: params[key] for key in ("kind", "id", "show") if key in params}
            items.append({"message": message, "code": error.code, **named})
        else:
            items.append(message)
    return items


def _asking(context):
    request = context.get("request")
    if request is None:
        return AnonymousUser(), None, None
    return request.user, request.auth, request._request


def read_references(field, row, value, context, page=None):
    """
    `value`'s references as the asking user sees them - worked out once for each row and field, and for every row of
    `page` - the rows a list is reading - at once.
    """
    user, auth, base = _asking(context)
    if row is None:
        return referencing.resolved_references(field, None, user, value, auth=auth, base=base)
    key = (field.name, user.pk)
    if not _fresh(row, key, value):
        rows = [row]
        if page is not None and any(each is row for each in page):
            rows = [
                each
                for each in page
                if isinstance(each, type(row)) and not _fresh(each, key, field.value_from_object(each))
            ]
        read = referencing.resolve_page([(field, each) for each in rows], user, auth=auth, base=base)
        for index, each in enumerate(rows):
            _cache_of(each)[key] = (field.value_from_object(each), read[index])
        if not _fresh(row, key, value):
            _cache_of(row)[key] = (
                value,
                referencing.resolved_references(field, row, user, value, auth=auth, base=base),
            )
    return row._isik_read_references[key][1]


def _cache_of(row):
    try:
        return row._isik_read_references
    except AttributeError:
        row._isik_read_references = {}
        return row._isik_read_references


def _fresh(row, key, value):
    # Kept with the value it was worked out for - a row given another value is worked out again.
    cache = _cache_of(row)
    return key in cache and cache[key][0] is value


def page_of(field):
    """The rows the list `field`'s serializer is in is reading - None outside a list, or before it reads them."""
    lister = getattr(field.parent, "parent", None)
    if not isinstance(lister, serializers.ListSerializer):
        return None
    rows = lister.instance
    if isinstance(rows, models.QuerySet):
        rows = rows._result_cache
    return rows if isinstance(rows, list) else None


class RichTextSerializerField(serializers.JSONField):
    """
    A `{"format": ..., "doc": {...}}` value, checked by `model_field` - a `RichTextField` - or, unset, by the field of
    the serializer's model it's bound to: a 400 for a document of another format, one its schema refuses, or one
    showing attachments that don't exist.
    """

    def __init__(self, *, model_field=None, **kwargs):
        self.model_field = model_field
        super().__init__(**kwargs)

    def bind(self, field_name, parent):
        super().bind(field_name, parent)
        if self.model_field is None:
            self.model_field = parent.Meta.model._meta.get_field(self.source)

    # The row its value was last read from - its frozen references are its own.
    _row = None

    def get_attribute(self, instance):
        self._row = instance if isinstance(instance, models.Model) else None
        return super().get_attribute(instance)

    def to_representation(self, value):
        value = super().to_representation(value)
        if not self.model_field.takes_references:
            return value
        return referencing.as_read(
            self.model_field, value, read_references(self.model_field, self._row, value, self.context, page_of(self))
        )

    def run_validation(self, data=serializers.empty):
        value = super().run_validation(data)
        if value is None:
            return value
        try:
            self.model_field.validate(value, None)
            if self.model_field.takes_references:
                user, auth, base = _asking(self.context)
                # A list's update - or a field with no serializer - has no stored value of its own.
                instance = getattr(self.parent, "instance", None)
                row = instance if isinstance(instance, models.Model) else None
                stored = getattr(row, self.model_field.attname, None)
                value = referencing.prepared_value(
                    self.model_field, value, user, stored=stored, auth=auth, base=base, row=row
                )
        except DjangoValidationError as refused:
            raise serializers.ValidationError(refused_items(refused)) from refused
        return value


class RichTextModelSerializerMixin:
    """Mix in before `ModelSerializer` - it wins the `serializer_field_mapping` lookup - so each `RichTextField` of the
    model is a `RichTextSerializerField`."""

    serializer_field_mapping = {**ModelSerializer.serializer_field_mapping, RichTextField: RichTextSerializerField}

    def save(self, **kwargs):
        # The asking user names what the save's texts name - the actions it sets off are theirs.
        with referencing.acting(_asking(self.context)[0]):
            return super().save(**kwargs)


class RichTextVariableSerializer(serializers.Serializer):
    name = serializers.CharField(help_text=gettext_lazy("The name a document shows it by."))
    label = serializers.CharField()
    snapshot = serializers.BooleanField(help_text=gettext_lazy("Whether its value freezes."))
    value = serializers.JSONField(
        allow_null=True, help_text=gettext_lazy("Its value - null where its source says where it comes from.")
    )
    source = serializers.CharField(
        allow_null=True, help_text=gettext_lazy("Where its value comes from, given for a document no row holds.")
    )
    frozen_at = serializers.DateTimeField(allow_null=True, help_text=gettext_lazy("When its value froze."))


@extend_schema_field(RichTextVariableSerializer(many=True))
class RichTextVariablesField(serializers.Field):
    """The variables of the row's rich text field `field_name`, each with its value - read-only."""

    def __init__(self, field_name, **kwargs):
        self.rich_text = field_name
        super().__init__(source="*", read_only=True, **kwargs)

    def to_representation(self, row):
        return row._meta.get_field(self.rich_text).variable_values(row)


class RichTextReferenceSerializer(serializers.Serializer):
    kind = serializers.CharField()
    id = serializers.CharField()
    show = serializers.CharField(help_text=gettext_lazy("The way it's shown."))
    text = serializers.CharField(help_text=gettext_lazy("What to show."))
    href = serializers.CharField(allow_null=True, help_text=gettext_lazy("Where it links - null for no link."))
    hidden = serializers.BooleanField(help_text=gettext_lazy("Whether the reader may not see what it names."))


@extend_schema_field(RichTextReferenceSerializer(many=True))
class RichTextReferencesField(serializers.Field):
    """The references of the row's rich text field `field_name`, as the asking user sees them - read-only."""

    def __init__(self, field_name, **kwargs):
        self.rich_text = field_name
        super().__init__(source="*", read_only=True, **kwargs)

    def to_representation(self, row):
        field = row._meta.get_field(self.rich_text)
        return read_references(field, row, getattr(row, field.attname), self.context, page_of(self))
