"""
`RichTextSerializerField` - a rich text value in a serializer, refused as its model field's `validate()` refuses it -
`RichTextModelSerializerMixin`, giving every `RichTextField` of a `ModelSerializer`'s model one, and
`RichTextVariablesField`, the variables of a row's rich text:

    class PageSerializer(RichTextModelSerializerMixin, BaseModelSerializer):
        variables = RichTextVariablesField("body")

        class Meta:
            model = Page
            fields = ["id", "body", "variables"]
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.serializers import ModelSerializer

from isik._internal.translation import gettext_lazy
from isik.django.apps.common.db.richtext.fields import RichTextField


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

    def run_validation(self, data=serializers.empty):
        value = super().run_validation(data)
        if value is None:
            return value
        try:
            self.model_field.validate(value, None)
        except DjangoValidationError as refused:
            raise serializers.ValidationError(refused.messages) from refused
        return value


class RichTextModelSerializerMixin:
    """Mix in before `ModelSerializer` - it wins the `serializer_field_mapping` lookup - so each `RichTextField` of the
    model is a `RichTextSerializerField`."""

    serializer_field_mapping = {**ModelSerializer.serializer_field_mapping, RichTextField: RichTextSerializerField}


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
