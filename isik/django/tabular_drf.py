"""
A list viewset's rows as a table (`isik.django.tabular`): the columns a caller may export, and a preview, of the
very rows the list shows - its queryset, filters and search:

    class PersonViewSet(TabularMixin, BaseModelViewSet):
        table = "people"
        export_permission = Permission.PEOPLE_EXPORT_PEOPLE
        preview_most = 20

    people = declare_table("people", model=User, title=_("People"), columns=[...],
                           rows=viewset_rows("people.views.PersonViewSet"))
    table_task("people.export_table", people, title=_("Export people"), secret=[], filename="people.csv",
               may_start=Permission.PEOPLE_EXPORT_PEOPLE)

- `GET <list>/columns/` - the table's columns the caller may export, in their groups (`Table.as_data()`).
- `GET <list>/preview/?tabular_columns=email&tabular_columns=labellings.name&tabular_numbered=labellings
  &tabular_rows=5&<the list's own query>` - the first rows, at most `preview_most`, numbered columns as wide as
  they need, and how many rows the export has: {"header": [...], "rows": [[...], ...], "total": n}.

Both need `export_permission`, refused with `missing` like any permission. An export is started as any task is -
`POST task-runs/ {"task": ..., "kwargs": {"columns": [...], "numbered": [...], "filters": "<the list's query
string>"}}` - and
`viewset_rows()` reads its rows in the worker through the same viewset, as its starter.
"""

from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory
from django.utils.module_loading import import_string
from drf_spectacular.drainage import isolate_view_method
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from isik._internal.translation import gettext as _
from isik.django import tabular
from isik.django.drf.error_handling import refusal
from isik.django.drf.permissions import django_permission
from isik.django.tabular import Refused


COLUMNS_PARAMETER = "tabular_columns"
NUMBERED_PARAMETER = "tabular_numbered"
ROWS_PARAMETER = "tabular_rows"


def _schema(view_class):
    """{action: its extend_schema()} - `columns/` and `preview/` as drf-spectacular describes them, by `view_class`."""
    named = view_class.__name__.removesuffix("ViewSet")
    field = inline_serializer(
        f"{named}ColumnsField", {"key": serializers.CharField(), "label": serializers.CharField()}
    )
    column = inline_serializer(
        f"{named}ColumnsColumn",
        {
            "key": serializers.CharField(),
            "label": serializers.CharField(),
            "fields": serializers.ListField(child=field, required=False),
            "layouts": serializers.ListField(
                child=serializers.ChoiceField([tabular.JOINED, tabular.NUMBERED]), required=False
            ),
        },
    )
    group = inline_serializer(
        f"{named}ColumnsGroup", {"label": serializers.CharField(), "columns": serializers.ListField(child=column)}
    )
    columns = inline_serializer(
        f"{named}Columns",
        {
            "name": serializers.CharField(),
            "title": serializers.CharField(),
            "groups": serializers.ListField(child=group),
        },
    )
    preview = inline_serializer(
        f"{named}Preview",
        {
            "header": serializers.ListField(child=serializers.CharField()),
            "rows": serializers.ListField(child=serializers.ListField(child=serializers.CharField())),
            "total": serializers.IntegerField(),
        },
    )
    chosen = OpenApiParameter(COLUMNS_PARAMETER, {"type": "array", "items": {"type": "string"}}, explode=True)
    numbered = OpenApiParameter(NUMBERED_PARAMETER, {"type": "array", "items": {"type": "string"}}, explode=True)
    rows = OpenApiParameter(ROWS_PARAMETER, {"type": "integer", "minimum": 1})
    return {
        "columns": extend_schema(responses=columns),
        "preview": extend_schema(responses=preview, parameters=[chosen, numbered, rows]),
    }


class TabularMixin:
    """`columns/` and `preview/` on a list viewset - see the module."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # Each action's own copy, described - extend_schema_view() would read every attribute of a class still being
        # made, a classproperty's included.
        for name, describe in _schema(cls).items():
            describe(isolate_view_method(cls, name))

    # The declared table - a `Table`, or its name.
    table = None
    # What a caller must hold to see the columns or a preview - a permission's name, a list, or all_of/any_of.
    export_permission = None
    # The most rows a preview shows.
    preview_most = None

    def get_table(self):
        return tabular.tables[self.table] if isinstance(self.table, str) else self.table

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action not in ("columns", "preview"):
            return permissions
        if self.export_permission is None:
            raise ImproperlyConfigured(
                _("%(view)s names no export_permission for its table.") % {"view": type(self).__name__}
            )
        return [*permissions, django_permission(self.export_permission)()]

    @action(detail=False, methods=["get"])
    def columns(self, request):
        """The columns you may export, in their groups - a related column with its fields and layouts."""
        return Response(self.get_table().as_data(request.user))

    @action(detail=False, methods=["get"])
    def preview(self, request):
        """The first rows of an export of the list's own rows, and how many rows the export has."""
        if self.preview_most is None:
            raise ImproperlyConfigured(_("%(view)s names no preview_most.") % {"view": type(self).__name__})
        try:
            count = min(int(request.query_params.get(ROWS_PARAMETER, self.preview_most)), self.preview_most)
        except ValueError:
            count = 0
        if count < 1:
            raise refusal(
                _("%(parameter)s is a number of rows, 1 or more.") % {"parameter": ROWS_PARAMETER},
                code="preview_rows_invalid",
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            preview = self.get_table().preview(
                request.user,
                request.query_params.getlist(COLUMNS_PARAMETER) or None,
                count=count,
                numbered=request.query_params.getlist(NUMBERED_PARAMETER),
                queryset=self.filter_queryset(self.get_queryset()),
            )
        except Refused as error:
            raise refusal(
                str(error), code="columns_refused", status=status.HTTP_403_FORBIDDEN, columns=error.keys
            ) from error
        return Response(preview)


def viewset_rows(viewset):
    """
    A table's `rows(user, filters)` reading them through `viewset` - a class or its dotted path - as `user`: its
    `list` queryset, filtered by `filters`, the list's query string. For nobody (the system), its queryset
    unfiltered by person - whatever its `get_queryset()` reads of a request's user, it reads of an anonymous one.
    """

    def rows(user, filters):
        from django.contrib.auth.models import AnonymousUser

        view_class = import_string(viewset) if isinstance(viewset, str) else viewset
        query = filters if isinstance(filters, str) else ""
        request = Request(RequestFactory().get(f"/?{query}"))
        request.user = user if user is not None else AnonymousUser()
        view = view_class(request=request, action="list", format_kwarg=None, args=(), kwargs={})
        return view.filter_queryset(view.get_queryset())

    return rows
