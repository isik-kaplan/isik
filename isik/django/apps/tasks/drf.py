"""
The tasks app's API, routed by the project:

    router.register("tasks", TaskViewSet, basename="tasks")
    router.register("task-runs", TaskRunViewSet, basename="task-runs")

`tasks/` lists the tasks a person may start, see the runs of, or configure - an undeclared one where `MAY_SEE`
lets them, `declared: false`. `PATCH tasks/<name>/` changes its `log`, `keep_runs_for` and `keep_files_for` within
its declaration's choices and bounds. `POST task-runs/` starts one - `{"task": name, "kwargs": {...},
"keep_files_for": ...}` - and `task-runs/` lists the runs a person may see, their own and those of tasks whose
`may_see` they hold, with `cancel/`, `run-again/` and `download/` on each.

A period is whole seconds, "forever", or - sent - null for the declaration's. A refusal is `{"detail", "code"}`,
with `missing` where the project shows a caller what they lack (`SHOWS_MISSING_PERMISSIONS`).
"""

import inspect
from datetime import timedelta
from functools import cache

from celery import current_app
from django.db.models import OuterRef, Q, Subquery
from django.http import FileResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from isik._internal.translation import gettext as _
from isik.common.utils.exemptions import makes_own_exemptions
from isik.django.apps.idempotency.drf import IdempotencyMixin
from isik.django.apps.tasks import conf, starting
from isik.django.apps.tasks.choices import Log, RunAction
from isik.django.apps.tasks.declarations import EVERYWHERE, PER_PERSON, declaration_of, declared, may
from isik.django.apps.tasks.runs import FOREVER, TASKS_OWN, effective_log, effective_period
from isik.django.apps.tasks.swapping import get_run_model, get_task_model
from isik.django.drf.error_handling import refusal
from isik.django.drf.viewsets.base import BaseViewSet
from isik.django.drf.viewsets.missing_permissions import shows_missing
from isik.django.drf.viewsets.preconditions import NoPrecondition, PreconditionMixin
from isik.django.drf.viewsets.schema_generation import none_during_schema_generation
from isik.django.drf.viewsets.swapped import SwappedModel
from isik.django.permissions import requirement_of


@makes_own_exemptions
def _own_exemptions():
    # isik's own, recorded at this line and left out of a project's listing and budgets.
    return {
        "configure": NoPrecondition(
            reason="sets each choice it names to the value it names, within code's bounds - two staff racing agree"
        ),
        "cancel": NoPrecondition(reason="asks the run to stop - one finished meanwhile is refused, not overwritten"),
        "run_again": NoPrecondition(reason="starts a new run from this one's input, changing nothing of this one"),
    }


_EXEMPT = _own_exemptions()


STATUSES = {
    "task_unknown": status.HTTP_404_NOT_FOUND,
    "no_file": status.HTTP_404_NOT_FOUND,
    "start_refused": status.HTTP_400_BAD_REQUEST,
    "keeps_no_file": status.HTTP_400_BAD_REQUEST,
    "keep_files_for_refused": status.HTTP_400_BAD_REQUEST,
    "task_running": status.HTTP_409_CONFLICT,
    "run_finished": status.HTTP_409_CONFLICT,
    "input_hidden": status.HTTP_409_CONFLICT,
    "task_locked": status.HTTP_409_CONFLICT,
}
# A period kept forever, as the API says it.
FOREVER_TEXT = "forever"


def refused(view, error):
    """Raises `error`, a `starting.Refused`, as the API answers it - `missing` where the caller may know it."""
    data = {}
    if shows_missing(view.request, view) and error.missing is not None:
        data["missing"] = error.missing.as_data()
    raise refusal(str(error), code=error.code, status=STATUSES.get(error.code, status.HTTP_403_FORBIDDEN), **data)


def _holds(requirement, user):
    return requirement is not None and requirement.held_by(user)


def seconds(period):
    """A period as the API says it: whole seconds, or "forever" for None."""
    return FOREVER_TEXT if period is None else int(period.total_seconds())


def _bound(value):
    return None if value is None else int(value.total_seconds())


# A period as the API says it: whole seconds, or "forever".
PERIOD_SCHEMA = {"oneOf": [{"type": "integer", "minimum": 0}, {"type": "string", "enum": [FOREVER_TEXT]}]}


@extend_schema_field({**PERIOD_SCHEMA, "nullable": True})
class PeriodField(serializers.Field):
    """Whole seconds, "forever" - or null, the declaration's. Reads as a timedelta, `None` for forever."""

    default_error_messages = {"invalid": _('Whole seconds, 0 or more, or "forever".')}

    def __init__(self, **kwargs):
        super().__init__(allow_null=True, **kwargs)

    def to_internal_value(self, data):
        if data == FOREVER_TEXT:
            return None
        if isinstance(data, bool) or not isinstance(data, int) or data < 0:
            self.fail("invalid")
        return timedelta(seconds=data)


def _one_at_a_time(rule):
    if rule is None or rule is EVERYWHERE or rule is PER_PERSON:
        return {None: None, EVERYWHERE: "everywhere", PER_PERSON: "per_person"}[rule]
    return list(rule)


def takes(name):
    """The arguments a start of `name` takes, each by name: whether it's required, and whether it's secret."""
    task = current_app.tasks.get(name)
    declaration = declaration_of(name)
    if task is None or declaration is None:
        return []
    kinds = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    return [
        {
            "name": each.name,
            "required": each.default is inspect.Parameter.empty,
            "secret": each.name in declaration.secret,
        }
        for each in inspect.signature(task.run).parameters.values()
        if each.kind in kinds
    ]


@extend_schema_field(PERIOD_SCHEMA)
class _PeriodValue(serializers.Field):
    pass


@extend_schema_field({**PERIOD_SCHEMA, "nullable": True})
class _CodePeriodValue(serializers.Field):
    pass


class TaskArgumentSerializer(serializers.Serializer):
    name = serializers.CharField()
    required = serializers.BooleanField()
    secret = serializers.BooleanField()


class TaskLogSerializer(serializers.Serializer):
    effective = serializers.ChoiceField(choices=Log.choices)
    code = serializers.ChoiceField(choices=Log.choices, allow_null=True)
    choices = serializers.ListField(child=serializers.ChoiceField(choices=Log.choices))


class TaskPeriodSerializer(serializers.Serializer):
    effective = _PeriodValue()
    code = _PeriodValue()
    least = serializers.IntegerField(allow_null=True)
    most = serializers.IntegerField(allow_null=True)
    forever_allowed = serializers.BooleanField()


@extend_schema_field(
    {
        "oneOf": [
            {"type": "string", "enum": ["everywhere", "per_person"]},
            {"type": "array", "items": {"type": "string"}},
        ],
        "nullable": True,
    }
)
class _OneAtATime(serializers.Field):
    pass


class TaskReadSerializer(serializers.Serializer):
    """A task as the API answers it - every key there for a task nobody declared too, empty or null."""

    name = serializers.CharField()
    title = serializers.CharField()
    description = serializers.CharField()
    declared = serializers.BooleanField()
    may_start = serializers.BooleanField()
    may_configure = serializers.BooleanField()
    locked = serializers.BooleanField()
    files = serializers.BooleanField()
    one_at_a_time = _OneAtATime()
    takes = TaskArgumentSerializer(many=True)
    log = TaskLogSerializer()
    keep_runs_for = TaskPeriodSerializer(allow_null=True)
    keep_files_for = TaskPeriodSerializer(allow_null=True)


class TaskSerializer(serializers.Serializer):
    """A task as a person sees it (`TaskReadSerializer`) - and, PATCHed, staff's choices of its log and periods."""

    log = serializers.ChoiceField(choices=Log.choices, allow_null=True, required=False)
    keep_runs_for = PeriodField(required=False)
    keep_files_for = PeriodField(required=False)

    def _period(self, row, period, declaration):
        bounds = getattr(declaration, f"{period}_bounds")
        return {
            "effective": seconds(effective_period(row.name, period, row)),
            "code": seconds(getattr(declaration, period)),
            "least": _bound(bounds.least),
            "most": _bound(bounds.most),
            "forever_allowed": bounds.holds(None),
        }

    def to_representation(self, row):
        user = self.context["request"].user
        declaration = declaration_of(row.name)
        data = {
            "name": row.name,
            "title": row.title,
            "description": "",
            "declared": declaration is not None,
            "may_start": False,
            "may_configure": False,
            "locked": True,
            "files": False,
            "one_at_a_time": None,
            "takes": [],
            "log": {"effective": conf.setting("UNDECLARED"), "code": None, "choices": []},
            "keep_runs_for": None,
            "keep_files_for": None,
        }
        if declaration is None:
            return data
        configurable = may(row.name, "may_configure")
        return {
            **data,
            "title": str(declaration.title),
            "description": str(declaration.description),
            "may_start": _holds(declaration.may_start, user),
            "may_configure": not declaration.locked and _holds(configurable, user),
            "locked": declaration.locked,
            "files": declaration.files,
            "one_at_a_time": _one_at_a_time(declaration.one_at_a_time),
            "takes": takes(row.name),
            "log": {
                "effective": effective_log(row.name, row),
                "code": declaration.log,
                "choices": [str(each) for each in declaration.log_choices],
            },
            "keep_runs_for": self._period(row, "keep_runs_for", declaration),
            "keep_files_for": self._period(row, "keep_files_for", declaration),
        }

    def validate(self, attrs):
        declaration = declaration_of(self.instance.name)
        problems = {}
        if attrs.get("log") is not None and attrs["log"] not in declaration.log_choices:
            problems["log"] = _("%(log)s isn't one this task's runs may be kept by.") % {"log": attrs["log"]}
        for period in ("keep_runs_for", "keep_files_for"):
            if period in self.initial_data and self.initial_data[period] is None:
                continue
            if period in attrs and not getattr(declaration, f"{period}_bounds").holds(attrs[period]):
                problems[period] = _("Outside what this task allows.")
        if problems:
            raise serializers.ValidationError(problems)
        return attrs

    def update(self, row, validated_data):
        if "log" in validated_data:
            row.log = validated_data["log"]
        for period, forever in FOREVER.items():
            if period not in validated_data:
                continue
            # Forever and the declaration's are both None as a period; forever is said beside it.
            setattr(row, period, validated_data[period])
            setattr(row, forever, self.initial_data[period] == FOREVER_TEXT)
        row.save()
        return row


class TaskStartSerializer(serializers.Serializer):
    task = serializers.CharField()
    kwargs = serializers.DictField(required=False, default=dict)
    keep_files_for = PeriodField(required=False)


class TaskRunSerializer(serializers.ModelSerializer):
    has_file = serializers.SerializerMethodField()
    parent_id = serializers.SerializerMethodField()
    may = serializers.SerializerMethodField()

    class Meta:
        model = None
        fields = (
            "id",
            "task_name",
            "task_id",
            "parent_task_id",
            "parent_id",
            "partition",
            "may",
            "state",
            "via",
            "schedule",
            "person_id",
            "person_name",
            "impersonator_id",
            "impersonator_name",
            "input",
            "input_hidden",
            "result",
            "error",
            "attempts",
            "progress_done",
            "progress_total",
            "progress_note",
            "cancel_asked_at",
            "has_file",
            "file_expires_at",
            "queued_at",
            "started_at",
            "finished_at",
        )
        read_only_fields = fields

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_has_file(self, run):
        return bool(run.file)

    @extend_schema_field({"type": "string", "nullable": True})
    def get_parent_id(self, run):
        """The run that sent it, where that one was kept - read with the runs where they're listed."""
        if hasattr(run, "kept_parent_id"):
            parent = run.kept_parent_id
        elif run.parent_task_id is None:
            parent = None
        else:
            sender = type(run)._default_manager.filter(task_id=run.parent_task_id).first()
            parent = None if sender is None else sender.pk
        return None if parent is None else str(parent)

    @extend_schema_field(serializers.ListField(child=serializers.ChoiceField(choices=RunAction.choices)))
    def get_may(self, run):
        return starting.may_do(run, self.context["request"].user)


@cache
def run_serializer_class():
    """`TaskRunSerializer` over the project's run model - one class, which a replay of a run's answer reads."""

    class Meta(TaskRunSerializer.Meta):
        model = get_run_model()

    return type("TaskRunSerializer", (TaskRunSerializer,), {"Meta": Meta})


def _undeclared_seen(user):
    """Whether `user` sees the runs of tasks nobody declared - by `MAY_SEE`."""
    fallback = conf.setting("MAY_SEE")
    return fallback is not None and requirement_of(fallback).held_by(user)


class TaskViewSet(IdempotencyMixin, PreconditionMixin, BaseViewSet):
    """The tasks a person may start, see the runs of, or configure: list, retrieve, configure (PATCH)."""

    model = SwappedModel(get_task_model)
    permission_classes = [IsAuthenticated]
    precondition_exempt_actions = {"partial_update": _EXEMPT["configure"]}
    # The tasks a person is offered are few, listed whole and unfiltered.
    pagination_class = None
    filter_backends = []
    lookup_field = "name"
    lookup_value_regex = "[^/]+"
    serializer_class = TaskSerializer

    def _offered(self, name, declaration):
        user = self.request.user
        rules = (declaration.may_start, may(name, "may_see"), may(name, "may_configure"))
        return any(_holds(requirement, user) for requirement in rules)

    @none_during_schema_generation
    def get_queryset(self):
        names = [name for name, declaration in declared.items() if self._offered(name, declaration)]
        offered = Q(name__in=names)
        if _undeclared_seen(self.request.user):
            offered |= ~Q(name__in=list(declared))
        return get_task_model()._default_manager.filter(offered, retired_at__isnull=True).order_by("name")

    @extend_schema(responses=TaskReadSerializer(many=True))
    def list(self, request):
        """The tasks you may start, see the runs of, or configure."""
        return Response(self.get_serializer(self.get_queryset(), many=True).data)

    @extend_schema(responses=TaskReadSerializer)
    def retrieve(self, request, name=None):
        """One task."""
        return Response(self.get_serializer(self.get_object()).data)

    @extend_schema(request=TaskSerializer, responses=TaskReadSerializer)
    def partial_update(self, request, name=None):
        """Changes how the task's runs are kept - `log`, `keep_runs_for`, `keep_files_for`; null for code's."""
        row = self.get_object()
        declaration = declaration_of(row.name)
        if declaration is None or declaration.locked:
            refused(self, starting.Refused(_("This task can't be changed."), code="task_locked"))
        configurable = may(row.name, "may_configure")
        if not _holds(configurable, request.user):
            missing = configurable and configurable.missing(request.user)
            message = _("You may not change this task.")
            refused(self, starting.Refused(message, code="configure_not_allowed", missing=missing))
        serializer = self.get_serializer(row, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(self.get_serializer(row).data)


class TaskRunViewSet(IdempotencyMixin, PreconditionMixin, BaseViewSet):
    """
    The runs a person may see: list (through the viewset's filter backends), retrieve, cancel, run-again, download -
    and create, starting a task: `{"task": name, "kwargs": {...}, "keep_files_for": ...}`.
    """

    model = SwappedModel(get_run_model)
    permission_classes = [IsAuthenticated]
    filterset_fields = ("task_name", "state", "via", "person_id", "parent_task_id")
    precondition_exempt_actions = {"cancel": _EXEMPT["cancel"], "run_again": _EXEMPT["run_again"]}
    # What a start is told it came from - a project naming its own sources subclasses it.
    via = "request"

    def impersonator(self, request):
        """Who really acts where `request.user` is somebody else's account - None unless the project says."""
        return None

    def get_serializer_class(self):
        return run_serializer_class()

    @none_during_schema_generation
    def get_queryset(self):
        user = self.request.user
        seen = [name for name in declared if _holds(may(name, "may_see"), user)]
        visible = Q(person_id=str(user.pk)) | Q(task_name__in=seen)
        if _undeclared_seen(user):
            visible |= ~Q(task_name__in=list(declared))
        runs = get_run_model()._default_manager
        # A task's id names one run.
        parent = runs.filter(task_id=OuterRef("parent_task_id")).values("pk")
        return runs.filter(visible).annotate(kept_parent_id=Subquery(parent)).order_by("-created_at")

    def list(self, request):
        """The runs you may see, newest first."""
        runs = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(runs)
        data = self.get_serializer(page if page is not None else runs, many=True).data
        return self.get_paginated_response(data) if page is not None else Response(data)

    def retrieve(self, request, pk=None):
        """One run."""
        return Response(self.get_serializer(self.get_object()).data)

    @extend_schema(request=TaskStartSerializer)
    def create(self, request):
        """Starts a task - `kwargs` its arguments, `keep_files_for` how long its file is kept."""
        given = TaskStartSerializer(data=request.data)
        given.is_valid(raise_exception=True)
        try:
            run = starting.start(
                given.validated_data["task"],
                by=request.user,
                kwargs=given.validated_data["kwargs"],
                via=self.via,
                impersonator=self.impersonator(request),
                keep_files_for=given.validated_data.get("keep_files_for", TASKS_OWN),
            )
        except starting.Refused as error:
            refused(self, error)
        return Response(self.get_serializer(run).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """Stops the run - a queued one now, a running one where it next says how far it is."""
        try:
            run = starting.cancel(self.get_object(), request.user)
        except starting.Refused as error:
            refused(self, error)
        return Response(self.get_serializer(run).data)

    @extend_schema(request=None)
    @action(detail=True, methods=["post"], url_path="run-again")
    def run_again(self, request, pk=None):
        """Starts the task again with this run's input."""
        try:
            run = starting.run_again(
                self.get_object(), request.user, via=self.via, impersonator=self.impersonator(request)
            )
        except starting.Refused as error:
            refused(self, error)
        return Response(self.get_serializer(run).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        """The run's file."""
        run = self.get_object()
        try:
            starting.check_download(run, request.user)
        except starting.Refused as error:
            refused(self, error)
        return FileResponse(run.file.open(), as_attachment=True)
