"""References in rich text - declared kinds, found as the writer may find them, their text the row's, read as the
reader may see them, frozen with their row."""

import functools

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import connection
from django.http import HttpRequest
from rest_framework import mixins
from rest_framework.exceptions import NotFound, Throttled
from rest_framework.permissions import IsAuthenticatedOrReadOnly
from rest_framework.throttling import BaseThrottle
from rest_framework.viewsets import GenericViewSet, ViewSet

from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.common.db.richtext.references import (
    EVERY_REFERENCE,
    Link,
    Mention,
    Reference,
    Referenced,
    Show,
    mentions_of,
    referenceable,
    safe_href,
)
from isik.django.conf import isik_areas
from tests.testapp.models import Memo, Widget
from tests.testapp.references import PersonReference, PersonViewSet, WidgetReference


FIELD = Memo._meta.get_field("body")
PERSON = referencing.references["person"]
WIDGET = referencing.references["widget"]


def reference(kind, id, show, text=None, **more):
    return {"type": "reference", "attrs": {"kind": kind, "id": str(id), "show": show, "text": text, **more}}


def body(*inline):
    return {"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "paragraph", "content": list(inline)}]}}


def texts(value):
    return [node["attrs"]["text"] for node in referencing.nodes_of(value["doc"], "reference")]


@pytest.fixture
def registry():
    """The registered kinds, put back as they were after the test."""
    kept = dict(referencing.references)
    yield referencing.references
    referencing.references.clear()
    referencing.references.update(kept)


@pytest.fixture
def alice(db):
    return get_user_model().objects.create(username="alice", email="alice@example.com")


@pytest.fixture
def bob(db):
    return get_user_model().objects.create(username="bob", email="")


@pytest.fixture
def gadget(alice):
    return Widget.objects.create(name="Gadget", count=3, owner=alice)


class TestDeclaring:
    def test_a_function_declared_static_is_the_function(self):
        def when(row):
            return True

        declared = type("Static", (Reference,), {"when": staticmethod(when), "on_delete": when})()

        assert declared.declared("when") is when
        assert declared.declared("on_delete") is when

    def test_a_show_of_no_function_is_refused(self):
        with pytest.raises(ImproperlyConfigured) as refused:
            Show("title")

        assert str(refused.value) == "A show is a function of the row giving its text or a Link - not 'title'."

    def test_a_show_is_labelled_by_its_function_s_name(self):
        def version_number(row):
            return row

        assert Show(version_number).label == "version number"
        assert Show(lambda row: row, label="Shown").label == "Shown"
        assert Show(version_number, frozen=False).frozen is False
        assert Show(version_number).frozen is None
        assert repr(Show(version_number)) == "Show('version number')"

    def test_a_bare_function_is_a_show(self):
        assert [show.label for show in PERSON.declared_shows().values()] == ["<lambda>", "Profile"]

    def test_mentions(self):
        assert mentions_of("@") == [Mention("@")]
        assert mentions_of(Mention("[[", closes="]]")) == [Mention("[[", "]]")]
        assert mentions_of(["@", Mention("#")]) == [Mention("@"), Mention("#")]
        assert mentions_of(("@",)) == [Mention("@")]
        assert Reference().mentions() == [Mention("@")]

    def test_a_field_s_terms(self):
        terms = Referenced("person", mention="+", filters={"is_staff": "true"}, narrow=len)

        assert (terms.kind, terms.mention, terms.filters, terms.narrow) == ("person", "+", {"is_staff": "true"}, len)
        assert Referenced("person").filters == {}
        assert repr(terms) == "Referenced('person')"

    @pytest.mark.parametrize("kind", ["", "Person", "1st", "a-b", None])
    def test_a_kind_that_s_no_name_is_refused(self, registry, kind):
        with pytest.raises(ImproperlyConfigured) as refused:
            referenceable(kind, label="X")(type("Named", (Reference,), {}))

        assert str(refused.value) == (
            f"A reference's kind is a lowercase letter and then lowercase letters, digits and _ - not {kind!r}."
        )

    def test_a_kind_registered_twice_is_refused(self, registry):
        with pytest.raises(ImproperlyConfigured) as refused:
            referenceable("person", label="X")(type("Again", (Reference,), {}))

        assert str(refused.value) == "Two references are registered as person."

    def test_registering(self, registry):
        made = referenceable("thing_2", label="Thing")(type("Thing", (Reference,), {}))

        assert made.kind == "thing_2"
        assert made.label == "Thing"
        assert isinstance(registry["thing_2"], made)
        assert repr(registry["thing_2"]) == "<Reference thing_2>"

    def test_the_test_project_s(self):
        assert isinstance(PERSON, PersonReference)
        assert isinstance(WIDGET, WidgetReference)

    def test_its_model(self):
        assert WIDGET.target_model is Widget
        assert PERSON.target_model is get_user_model()
        assert Reference().target_model is None
        assert type("Bare", (Reference,), {"viewset": object})().target_model is None

    def test_how_it_finds(self):
        assert WIDGET.finds_by_queryset() is True
        assert PERSON.finds_by_queryset() is False
        assert Reference().queryset(None) is None

    @pytest.mark.parametrize(("given", "imported"), [({}, []), ({"REFERENCES": "some.module"}, ["some.module"])])
    def test_importing_the_setting_s_module_once_ready(self, settings, monkeypatch, given, imported):
        from django.apps import apps

        from isik.django.apps.common import apps as common
        from isik.django.apps.common.db import constraints

        seen = []
        monkeypatch.setattr(constraints, "install", lambda: None)
        monkeypatch.setattr(common.importlib, "import_module", seen.append)
        isik_areas(settings).RICHTEXT = given

        apps.get_app_config("isik_common").ready()

        assert seen[2:] == imported


class TestLinks:
    @pytest.mark.parametrize("href", ["/a", "/a/b?c=d#e", "https://example.com/a", "http://example.com", "/ü"])
    def test_an_address_or_a_path(self, href):
        assert safe_href(href, "x") == href

    @pytest.mark.parametrize(
        "href",
        [
            "//example.com/a",
            "/\\example.com",
            "javascript:alert(1)",
            "https:/a",
            "ftp://example.com",
            "a/b",
            "",
            "/a b",
            "/a\nb",
            "https://example.com/\\a",
            None,
        ],
    )
    def test_anything_else_is_refused(self, href):
        with pytest.raises(ImproperlyConfigured) as refused:
            safe_href(href, "widget's show link")

        assert str(refused.value) == (
            f"widget's show link links to {href!r} - a link is an http(s) address or a path of this site."
        )

    def test_shown(self, gadget):
        assert referencing.shown(WIDGET, "link", gadget) == {"text": "Gadget", "href": f"/widgets/{gadget.pk}/"}
        assert referencing.shown(WIDGET, "count", gadget) == {"text": "3", "href": None}
        gadget.count = 0
        assert referencing.shown(WIDGET, "count", gadget) is None

    def test_a_show_linking_elsewhere_is_refused(self, registry, gadget):
        registry["widget"].shows = {"link": Show(lambda widget: Link("x", "javascript:x"))}
        try:
            with pytest.raises(ImproperlyConfigured):
                referencing.shown(registry["widget"], "link", gadget)
        finally:
            del registry["widget"].shows


class TestTheRows:
    def test_resolving_skips_ids_that_are_none(self, gadget):
        assert WIDGET.resolve([str(gadget.pk), "nope", "0190a000-0000-7000-8000-000000000000"]) == {
            str(gadget.pk): gadget
        }

    def test_a_row_s_text_in_a_search(self, gadget):
        assert WIDGET.text(gadget) == "Gadget"
        assert WIDGET.hint(gadget) is None

    def test_a_row_s_text_where_its_first_show_says_nothing(self, registry, gadget):
        registry["widget"].shows = {"count": WIDGET.declared_shows()["count"]}
        try:
            gadget.count = 0
            assert registry["widget"].text(gadget) == str(gadget)
            gadget.count = 4
            assert registry["widget"].text(gadget) == "4"
        finally:
            del registry["widget"].shows

    def test_a_row_s_text_with_no_shows(self, gadget):
        bare = type("Bare", (Reference,), {"model": Widget})()

        assert bare.text(gadget) == str(gadget)

    def test_a_person_s_hint(self, alice, bob):
        assert PERSON.hint(alice) == "alice@example.com"
        assert PERSON.hint(bob) is None


@pytest.mark.django_db
class TestFinding:
    def test_by_queryset(self, alice, bob, gadget):
        Widget.objects.create(name="Other", owner=bob)

        assert list(referencing.findable(WIDGET, alice)) == [gadget]
        assert list(referencing.findable(WIDGET, AnonymousUser())) == []
        assert list(referencing.findable(WIDGET, None)) == []

    def test_searching_its_fields(self, alice):
        found = Widget.objects.create(name="Blue gadget", owner=alice)
        Widget.objects.create(name="Red", owner=alice)

        assert list(referencing.findable(WIDGET, alice, q="GADGET")) == [found]

    def test_to_ids(self, alice, gadget):
        Widget.objects.create(name="Other", owner=alice)

        assert list(referencing.findable(WIDGET, alice, ids=[str(gadget.pk), "nope"])) == [gadget]

    def test_narrowed_by_the_field(self, alice, gadget):
        Widget.objects.create(name="Other", owner=alice)
        terms = Referenced("widget", narrow=lambda rows, user: rows.filter(name__startswith="G", owner=user))

        assert list(referencing.findable(WIDGET, alice, terms=terms)) == [gadget]

    def test_through_its_viewset(self, alice, bob):
        gone = get_user_model().objects.create(username="carol", email="carol@example.com", is_active=False)

        found = referencing.findable(PERSON, alice)

        assert set(found) == {alice, bob}
        assert gone not in found

    def test_searching_through_its_viewset(self, alice, bob):
        assert list(referencing.findable(PERSON, alice, q="example.com")) == [alice]

    def test_its_viewset_s_filters(self, alice, bob):
        bob.is_staff = True
        bob.save()

        assert list(referencing.findable(PERSON, alice, filters={"is_staff": "true"})) == [bob]

    def test_the_fixed_filters_win(self, alice):
        get_user_model().objects.create(username="carol", email="carol@example.com", is_active=False)

        found = referencing.findable(PERSON, alice, filters={"is_active": "false"})

        assert list(found) == [alice]

    def test_a_field_s_fixed_filters(self, alice, bob):
        bob.is_staff = True
        bob.save()

        found = referencing.findable(PERSON, alice, terms=Referenced("person", filters={"is_staff": "false"}))

        assert list(found) == [alice]

    def test_nobody_by_its_viewset_s_permissions(self, alice):
        assert list(referencing.findable(PERSON, AnonymousUser())) == []

    @pytest.mark.parametrize("raised", [NotFound, Throttled])
    def test_nobody_where_its_initial_refuses(self, monkeypatch, alice, raised):
        def initial(self, request):
            raise raised()

        monkeypatch.setattr(PersonViewSet, "initial", initial)

        if raised is NotFound:
            assert list(referencing.findable(PERSON, alice)) == []
        else:
            with pytest.raises(Throttled):
                list(referencing.findable(PERSON, alice))

    def test_its_viewset_s_throttles_aren_t_asked(self, monkeypatch, alice):
        class Refuses(BaseThrottle):
            def allow_request(self, request, view):
                return False

        monkeypatch.setattr(PersonViewSet, "throttle_classes", [Refuses])

        assert alice in referencing.findable(PERSON, alice)

    def test_its_viewset_reading_its_address(self, monkeypatch, alice):
        def get_queryset(self):
            return get_user_model().objects.filter(pk=self.kwargs["team"])

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)

        with pytest.raises(ImproperlyConfigured) as refused:
            referencing.findable(PERSON, alice)

        assert str(refused.value) == (
            "PersonViewSet reads 'team' from its address, which a reference's search has none of - a viewset under "
            "another's address is named by queryset(user) instead."
        )

    def test_its_viewset_reads_the_asking_request_s_address(self, rf, monkeypatch, alice):
        seen = []

        def get_queryset(self):
            seen.append((self.kwargs, self.request.path, self.request.query_params.dict(), self.action))
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)
        base = rf.get("/v0/references/search/", HTTP_ACCEPT_LANGUAGE="tr")
        base.resolver_match = type("Match", (), {"kwargs": {"version": "v0"}})()

        referencing.findable(PERSON, alice, q="al", base=base)

        assert seen == [({"version": "v0"}, "/v0/references/search/", {"is_active": "true", "search": "al"}, "list")]

    def test_its_viewset_reads_what_middleware_set_on_the_asking_request(self, rf, monkeypatch, alice):
        seen = []

        def get_queryset(self):
            asked = self.request._request
            seen.append(
                (self.request.tenant, asked.session, asked.method, asked.POST.dict(), asked.GET.dict(), asked.FILES)
            )
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)
        base = rf.post("/v0/references/search/?q=x", {"posted": "1"})
        base.tenant, base.session, base.user = "acme", {"k": "v"}, "someone else"
        base.META["HTTP_X_SEEN"] = "yes"

        referencing.findable(PERSON, alice, base=base)

        assert seen == [("acme", {"k": "v"}, "GET", {}, {"is_active": "true"}, {})]
        assert "HTTP_X_SEEN" in base.META

    def test_its_own_body_method_and_forms_arent_carried(self, rf, monkeypatch, alice):
        own = ["method", "POST", "FILES", "_post", "_files", "_body", "_stream", "_read_started", "environ"]
        own += ["content_type", "content_params", "_force_auth_user", "_force_auth_token"]
        seen = []

        def get_queryset(self):
            seen.extend(vars(self.request._request).values())
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)
        base = HttpRequest()
        sentinel = object()
        for name in own:
            setattr(base, name, sentinel)

        referencing.findable(PERSON, alice, base=base)

        assert seen and sentinel not in seen

    def test_none_without_a_viewset_or_queryset(self, alice):
        bare = type("Bare", (Reference,), {"model": Widget})()

        assert list(referencing.findable(bare, alice)) == []

    def test_a_reference_searching_its_own_fields_through_a_viewset(self, registry, alice, bob):
        registry["person"].search = ["username"]
        try:
            assert list(referencing.findable(registry["person"], alice, q="bo")) == [bob]
        finally:
            del registry["person"].search

    def test_the_filters_a_writer_may_pass(self, alice):
        assert referencing.writer_filters(PERSON, alice) == {
            "is_staff": {"label": "Staff status", "type": "boolean", "multiple": False, "choices": None},
            "date_joined__gte": {
                "label": "Date joined is greater than or equal to",
                "type": "text",
                "multiple": False,
                "choices": None,
            },
        }
        terms = Referenced("person", filters={"is_staff": "x", "date_joined__gte": "x"})
        assert referencing.writer_filters(PERSON, alice, terms) == {}
        assert referencing.writer_filters(PERSON, AnonymousUser()) is None
        assert referencing.writer_filters(PERSON, None) is None
        assert referencing.writer_filters(WIDGET, alice) == {}

    def test_no_filters_without_django_filter(self, monkeypatch, alice):
        monkeypatch.setattr(PersonViewSet, "filter_backends", [])

        assert referencing.writer_filters(PERSON, alice) == {}

    def test_cursors(self):
        assert referencing.after_cursor(referencing.cursor_of("0190a")) == "0190a"
        with pytest.raises(ValueError):
            referencing.after_cursor("_w")


@pytest.mark.django_db
class TestTheField:
    def test_what_it_takes(self):
        assert FIELD.takes_references is True
        assert FIELD.freezes is True
        assert list(referencing.taken(FIELD)) == ["widget", "person"]
        assert referencing.field_mentions(PERSON, referencing.taken(FIELD)["person"]) == [
            Mention("@"),
            Mention("[[", "]]"),
        ]
        assert referencing.field_mentions(WIDGET, referencing.taken(FIELD)["widget"]) == [Mention("@")]

    def test_every_kind(self, monkeypatch):
        monkeypatch.setattr(FIELD, "reference_kinds", EVERY_REFERENCE)

        assert sorted(referencing.taken(FIELD)) == ["person", "widget"]

    def test_a_kind_not_registered_is_left_out(self, monkeypatch):
        monkeypatch.setattr(FIELD, "reference_kinds", ["widget", "nothing"])

        assert list(referencing.taken(FIELD)) == ["widget"]

    def test_valid(self, gadget):
        FIELD.validate(body(reference("widget", gadget.pk, "link", "Gadget")), None)

    @pytest.mark.parametrize(
        ("node", "code", "message"),
        [
            (
                reference("widget", "1", "link", href="/x", resolved={}),
                "invalid_reference",
                "A reference holds kind, id, show and text - not href, resolved.",
            ),
            (
                reference("widget", "1", "link") | {"attrs": {"kind": "widget", "id": 1, "show": "link"}},
                "invalid_reference",
                "A reference's id and text are strings.",
            ),
            (reference("widget", "", "link"), "invalid_reference", "A reference's id and text are strings."),
            (reference("widget", "1", "link", text=3), "invalid_reference", "A reference's id and text are strings."),
            (reference("nothing", "1", "link"), "unknown_kind", "body takes no reference of 'nothing'."),
            (reference("widget", "1", "name"), "unknown_show", "A widget is shown no way called 'name'."),
        ],
    )
    def test_refused(self, node, code, message):
        with pytest.raises(ValidationError) as refused:
            FIELD.validate(body(node), None)

        [error] = refused.value.error_list
        assert (error.code, next(iter(error))) == (code, message)
        assert error.params["kind"] == node["attrs"]["kind"]
        assert error.params["id"] == node["attrs"]["id"]

    def test_an_unknown_show_names_it(self):
        with pytest.raises(ValidationError) as refused:
            FIELD.validate(body(reference("widget", "1", "name")), None)

        assert refused.value.error_list[0].params == {"kind": "widget", "id": "1", "show": "name"}

    def test_a_field_taking_none_refuses_one(self):
        from tests.testapp.models import Notice

        with pytest.raises(ValidationError) as refused:
            Notice._meta.get_field("body").validate(body(reference("widget", "1", "link")), None)

        assert [error.code for error in refused.value.error_list] == ["unknown_kind"]

    def test_a_document_without_references(self):
        from tests.testapp.models import Notice

        Notice._meta.get_field("body").validate(body({"type": "text", "text": "Hi"}), None)


@pytest.mark.django_db
class TestSaving:
    def test_each_text_is_the_row_s(self, alice, gadget):
        value = body(reference("widget", gadget.pk, "link", "Anything"), reference("widget", gadget.pk, "count", "?"))

        prepared = referencing.prepared_value(FIELD, value, alice)

        assert texts(prepared) == ["Gadget", "3"]
        assert prepared["format"] == "tiptap"

    def test_a_show_with_nothing_yet_keeps_its_stored_text(self, alice, gadget):
        gadget.count = 0
        gadget.save()
        stored = body(reference("widget", gadget.pk, "count", "3"))

        assert texts(referencing.prepared_value(FIELD, stored, alice, stored=stored)) == ["3"]
        assert texts(referencing.prepared_value(FIELD, stored, alice)) == [""]

    def test_naming_a_row_the_writer_may_not_find_is_refused(self, alice, bob, gadget):
        value = body(reference("widget", gadget.pk, "link", "x"), reference("widget", "nope", "link", "y"))

        with pytest.raises(ValidationError) as refused:
            referencing.prepared_value(FIELD, value, bob)

        assert [(error.code, error.params) for error in refused.value.error_list] == [
            ("reference_not_found", {"kind": "widget", "id": str(gadget.pk)}),
            ("reference_not_found", {"kind": "widget", "id": "nope"}),
        ]
        assert next(iter(refused.value.error_list[0])) == f"There's no widget {gadget.pk} to name."

    def test_one_already_named_stays_with_its_stored_text(self, bob, gadget):
        stored = body(reference("widget", gadget.pk, "link", "Old name"))
        value = body({"type": "text", "text": "Hi "}, reference("widget", gadget.pk, "link", "Forged"))

        assert texts(referencing.prepared_value(FIELD, value, bob, stored=stored)) == ["Old name"]

    def test_showing_one_another_way_names_it_anew(self, bob, gadget):
        stored = body(reference("widget", gadget.pk, "link", "Gadget"))

        with pytest.raises(ValidationError) as refused:
            referencing.prepared_value(FIELD, body(reference("widget", gadget.pk, "count")), bob, stored=stored)

        assert [error.code for error in refused.value.error_list] == ["reference_not_found"]

    def test_one_the_writer_finds_gets_its_row_s_text_again(self, alice, gadget):
        stored = body(reference("widget", gadget.pk, "link", "Old name"))

        assert texts(referencing.prepared_value(FIELD, stored, alice, stored=stored)) == ["Gadget"]

    def test_a_person_through_the_viewset(self, alice, bob):
        value = body(reference("person", bob.pk, "name", "x"))

        assert texts(referencing.prepared_value(FIELD, value, alice)) == ["bob"]
        with pytest.raises(ValidationError):
            referencing.prepared_value(FIELD, value, AnonymousUser())

    def test_a_person_the_viewset_refuses_through_initial(self, monkeypatch, alice, bob):
        def initial(self, request):
            raise NotFound()

        monkeypatch.setattr(PersonViewSet, "initial", initial)

        with pytest.raises(ValidationError) as refused:
            referencing.prepared_value(FIELD, body(reference("person", bob.pk, "name")), alice)

        assert [error.code for error in refused.value.error_list] == ["reference_not_found"]

    def test_nothing_to_prepare(self, alice):
        from tests.testapp.models import Notice

        assert referencing.prepared_value(FIELD, None, alice) is None
        plain = body({"type": "text", "text": "Hi"})
        assert referencing.prepared_value(Notice._meta.get_field("body"), plain, alice) is plain

    def test_two_of_one_row_are_asked_once(self, alice, gadget, django_assert_num_queries):
        value = body(*[reference("widget", gadget.pk, "link")] * 3, reference("person", alice.pk, "name"))

        with django_assert_num_queries(2):
            referencing.prepared_value(FIELD, value, alice)


@pytest.mark.django_db
class TestFreezing:
    def test_freezing_keeps_each_frozen_show(self, alice, gadget):
        memo = Memo.objects.create(
            body=body(
                reference("widget", gadget.pk, "link", "Gadget"),
                reference("widget", gadget.pk, "live", "Gadget"),
                reference("person", alice.pk, "profile", "alice"),
                reference("widget", gadget.pk, "link", "Gadget"),
            ),
            published=True,
        )

        frozen = memo.body_variables["references"]

        assert frozen == [
            {
                "kind": "widget",
                "id": str(gadget.pk),
                "show": "link",
                "text": "Gadget",
                "href": f"/widgets/{gadget.pk}/",
            },
            {"kind": "person", "id": str(alice.pk), "show": "profile", "text": "alice", "href": f"/people/{alice.pk}/"},
        ]
        assert memo.body_variables["values"] == {}

    def test_a_frozen_show_stays_what_it_was(self, alice, gadget):
        memo = Memo.objects.create(
            body=body(reference("widget", gadget.pk, "link", "Gadget"), reference("widget", gadget.pk, "live", "G")),
            published=True,
        )
        gadget.name = "Renamed"
        gadget.save()

        seen = FIELD.resolved_references(Memo.objects.get(pk=memo.pk), alice)

        assert [(each["show"], each["text"], each["href"]) for each in seen] == [
            ("link", "Gadget", f"/widgets/{gadget.pk}/"),
            ("live", "Renamed", None),
        ]

    def test_a_show_with_nothing_yet_can_t_freeze(self, alice, gadget):
        gadget.count = 0
        gadget.save()
        memo = Memo(
            body=body(reference("widget", gadget.pk, "count"), reference("widget", "gone", "link")), published=True
        )

        with pytest.raises(ValidationError) as refused:
            memo.save()

        assert [(error.code, error.params) for error in refused.value.error_list] == [
            ("nothing_to_freeze", {"kind": "widget", "id": str(gadget.pk), "show": "count"}),
            ("nothing_to_freeze", {"kind": "widget", "id": "gone", "show": "link"}),
        ]
        assert next(iter(refused.value.error_list[0])) == (
            f"The widget {gadget.pk} has nothing to show as count yet, so it can't freeze."
        )

    def test_a_show_that_raises_can_t_freeze(self, registry, gadget):
        def broken(widget):
            raise LookupError("no version")

        registry["widget"].shows = {**WIDGET.declared_shows(), "count": Show(broken)}
        try:
            with pytest.raises(ValidationError) as refused:
                Memo.objects.create(body=body(reference("widget", gadget.pk, "count")), published=True)
        finally:
            del registry["widget"].shows

        assert [error.code for error in refused.value.error_list] == ["nothing_to_freeze"]

    def test_a_show_linking_elsewhere_isn_t_frozen(self, registry, gadget):
        registry["widget"].shows = {"link": Show(lambda widget: Link("x", "javascript:x"))}
        try:
            with pytest.raises(ImproperlyConfigured):
                Memo.objects.create(body=body(reference("widget", gadget.pk, "link")), published=True)
        finally:
            del registry["widget"].shows

    def test_full_clean_refuses_it_before_saving(self, gadget):
        gadget.count = 0
        gadget.save()
        memo = Memo(body=body(reference("widget", gadget.pk, "count")), published=True)

        with pytest.raises(ValidationError) as refused:
            memo.full_clean()

        assert refused.value.message_dict["body"] == [
            f"The widget {gadget.pk} has nothing to show as count yet, so it can't freeze."
        ]

    def test_a_draft_freezes_nothing(self, gadget):
        gadget.count = 0
        gadget.save()
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "count")))

        memo.full_clean()
        assert memo.body_variables is None

    def test_once_frozen_it_s_asked_no_more(self, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "count")), published=True)
        gadget.count = 0
        gadget.save()

        memo.full_clean()

    def test_an_empty_row_freezes_no_reference(self):
        memo = Memo.objects.create(published=True)

        assert memo.body_variables["references"] == []

    def test_a_kind_no_longer_taken_isn_t_frozen(self, monkeypatch, gadget):
        memo = Memo(body=body(reference("widget", gadget.pk, "link")), published=True)
        monkeypatch.setattr(FIELD, "reference_kinds", ["person"])

        assert referencing.frozen_references(FIELD, memo) == []

    def test_a_field_freezing_variables_alone(self):
        from tests.testapp.models import Notice

        notice = Notice.objects.create(body=body(), published=True)

        assert "references" not in notice.body_variables


@pytest.mark.django_db
class TestReading:
    def test_as_a_reader_who_may_find_them(self, alice, gadget):
        memo = Memo.objects.create(
            body=body(reference("widget", gadget.pk, "link", "Gadget"), reference("person", alice.pk, "name", "alice"))
        )

        assert FIELD.resolved_references(memo, alice) == [
            {
                "kind": "widget",
                "id": str(gadget.pk),
                "show": "link",
                "text": "Gadget",
                "href": f"/widgets/{gadget.pk}/",
                "hidden": False,
            },
            {"kind": "person", "id": str(alice.pk), "show": "name", "text": "alice", "href": None, "hidden": False},
        ]

    def test_as_one_who_may_not(self, bob, gadget):
        memo = Memo.objects.create(
            body=body(reference("widget", gadget.pk, "link", "Gadget"), reference("person", bob.pk, "name", "bob"))
        )

        seen = FIELD.resolved_references(memo, AnonymousUser())

        assert seen == [
            {"kind": "widget", "id": str(gadget.pk), "show": "link", "text": "Gadget", "href": None, "hidden": False},
            {"kind": "person", "id": str(bob.pk), "show": "name", "text": "Someone", "href": None, "hidden": True},
        ]
        assert FIELD.resolved_references(memo) == seen

    def test_a_frozen_value_is_hidden_too(self, alice):
        memo = Memo.objects.create(body=body(reference("person", alice.pk, "profile", "alice")), published=True)

        [seen] = FIELD.resolved_references(memo, AnonymousUser())

        assert (seen["text"], seen["href"], seen["hidden"]) == ("Someone", None, True)

    def test_a_row_that_s_gone(self, alice, gadget):
        memo = Memo.objects.create(
            body=body(reference("widget", gadget.pk, "link", "Gadget"), reference("person", alice.pk, "name", "alice"))
        )
        gadget.delete()
        alice.delete()

        seen = FIELD.resolved_references(memo, None)

        assert [(each["text"], each["href"], each["hidden"]) for each in seen] == [
            ("Gadget", None, False),
            ("Someone", None, True),
        ]

    def test_a_kind_no_longer_registered(self, registry, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Gadget")))
        del registry["widget"]

        assert FIELD.resolved_references(memo, alice) == [
            {"kind": "widget", "id": str(gadget.pk), "show": "link", "text": "Gadget", "href": None, "hidden": False}
        ]

    def test_a_show_no_longer_declared(self, alice, gadget):
        memo = Memo(body=body(reference("widget", gadget.pk, "gone", "Gadget")))

        [seen] = referencing.resolved_references(FIELD, memo, alice)

        assert (seen["text"], seen["href"]) == ("Gadget", None)

    def test_a_show_with_nothing_yet(self, alice, gadget):
        gadget.count = 0
        gadget.save()
        memo = Memo(body=body(reference("widget", gadget.pk, "count", "3")))

        [seen] = referencing.resolved_references(FIELD, memo, alice)

        assert (seen["text"], seen["href"]) == ("3", None)

    def test_a_missing_text(self, alice):
        memo = Memo(body=body(reference("widget", "gone", "link")))

        [seen] = referencing.resolved_references(FIELD, memo, alice)

        assert seen["text"] == ""

    def test_nothing_to_read(self, alice):
        assert referencing.resolved_references(FIELD, Memo(), alice) == []
        assert referencing.resolved_references(FIELD, None, alice) == []
        assert referencing.as_read(FIELD, None, []) is None

    def test_a_value_no_row_holds(self, alice, gadget):
        seen = referencing.resolved_references(FIELD, None, alice, body(reference("widget", gadget.pk, "link")))

        assert seen[0]["text"] == "Gadget"

    def test_one_query_a_kind(self, alice, gadget, django_assert_num_queries):
        memo = Memo.objects.create(
            body=body(*[reference("widget", gadget.pk, "link")] * 3, reference("widget", gadget.pk, "count"))
        )

        with django_assert_num_queries(2):
            FIELD.resolved_references(memo, alice)

    def test_one_at_a_time_by_visible_to(self, registry, alice, gadget):
        asked = []

        class Shown(WidgetReference):
            def visible_to(self, reader, target):
                asked.append((reader, target))
                return reader.is_anonymous

        registry["widget"] = Shown()
        registry["widget"].kind = "widget"
        memo = Memo(body=body(reference("widget", gadget.pk, "link")))

        assert referencing.resolved_references(FIELD, memo, alice)[0]["href"] is None
        assert referencing.resolved_references(FIELD, memo, None)[0]["href"] == f"/widgets/{gadget.pk}/"
        assert asked[0] == (alice, gadget)

    def test_visible_to_by_default(self, alice, bob, gadget):
        assert WIDGET.visible_to(alice, gadget) is True
        assert WIDGET.visible_to(bob, gadget) is False
        assert WIDGET.visible(alice, []) == set()

    def test_a_reader_s_document(self, bob):
        memo = Memo(body=body(reference("person", bob.pk, "name", "bob"), {"type": "text", "text": "!"}))
        seen = referencing.resolved_references(FIELD, memo, None)

        read = referencing.as_read(FIELD, memo.body, seen)

        assert texts(read) == ["Someone"]
        assert texts(memo.body) == ["bob"]

    def test_as_markdown_and_text(self, alice, gadget):
        memo = Memo.objects.create(
            body=body(
                {"type": "text", "text": "See "},
                reference("widget", gadget.pk, "link", "Gadget"),
                {"type": "text", "text": " and "},
                reference("person", alice.pk, "name", "alice"),
            )
        )

        assert FIELD.render_markdown(memo, alice) == f"See [Gadget](/widgets/{gadget.pk}/) and alice"
        assert FIELD.render_markdown(memo) == "See Gadget and Someone"
        assert FIELD.render_text(memo, alice) == "See Gadget and alice"
        assert FIELD.render_text(memo) == "See Gadget and Someone"


class TestMarkdown:
    def test_the_round_trip(self):
        value = body(
            {"type": "text", "text": "See "},
            reference("widget", "0190/a b", "link", "Gadget [1]"),
            reference("person", "7", "na#me", "*x*"),
        )

        written = FIELD.to_markdown(value, round_trip=True)

        assert written == "See [Gadget \\[1\\]](ref:widget/0190%2Fa%20b#link)[\\*x\\*](ref:person/7#na%23me)"
        assert FIELD.from_markdown(written) == value

    def test_a_reference_with_marks(self):
        value = body(
            reference("widget", "1", "link", "Gadget") | {"marks": [{"type": "bold"}]},
            {"type": "text", "text": "x", "marks": [{"type": "bold"}]},
        )

        assert FIELD.from_markdown(FIELD.to_markdown(value, round_trip=True)) == value

    def test_read_back_from_marked_text(self):
        value = FIELD.from_markdown("[a *b* `c`](ref:widget/1#link)")

        assert value == body(reference("widget", "1", "link", "a b c"))

    def test_an_ordinary_link_stays_one(self):
        value = FIELD.from_markdown("[a](ref:widget/1) [b](https://example.com)")

        assert referencing.nodes_of(value["doc"], "reference") == []

    def test_one_inside_a_link(self):
        value = body(
            reference("widget", "1", "link", "Gadget") | {"marks": [{"type": "link", "attrs": {"href": "/x"}}]}
        )

        with pytest.raises(ValueError) as refused:
            FIELD.to_markdown(value, round_trip=True)

        assert str(refused.value) == "A reference inside a link has no Markdown form to read back."
        assert (
            FIELD.to_markdown(
                value, references=[{"kind": "widget", "id": "1", "show": "link", "text": "Gadget", "href": "/w"}]
            )
            == "[Gadget](/x)"
        )

    def test_for_readers_never_a_ref_address(self):
        value = body(reference("widget", "1", "link", "Gadget"))

        assert FIELD.to_markdown(value) == "Gadget"
        assert FIELD.to_text(value) == "Gadget"

    def test_a_reference_without_text(self):
        value = body(reference("widget", "1", "link"))

        assert FIELD.to_markdown(value) == ""
        assert FIELD.to_text(value) == ""
        assert FIELD.to_markdown(value, round_trip=True) == "[](ref:widget/1#link)"


@pytest.mark.django_db
class TestChecks:
    def test_the_test_project_has_none(self):
        assert referencing.declaration_problems() == []
        assert referencing.field_problems("testapp.Memo.body", FIELD) == []
        assert referencing.declaration_warnings() == []

    def test_a_reference_with_no_model(self, registry):
        registry["bare"] = type("Bare", (Reference,), {"kind": "bare"})()

        assert referencing.declaration_problems() == [
            "The reference bare names no model - give it model, or a viewset with a queryset."
        ]
        assert referencing.declaration_warnings() == [
            "The reference bare finds nothing for anyone - give it a viewset, or queryset(user)."
        ]

    def test_a_reference_s_parts(self, registry):
        class Broken(Reference):
            kind = "broken"
            model = Widget
            viewset = PersonViewSet
            search = ["name", "nothing__x", "owner__username"]
            shows = {}
            mention = [
                Mention(""),
                Mention("{{x"),
                Mention("a b", closes="}}"),
                Mention("#", closes=" "),
                Mention("!", closes=""),
            ]
            filters = {"is_active": "true", "nothing": "x"}

        registry["broken"] = Broken()

        assert referencing.declaration_problems() == [
            "The reference broken names testapp.Widget, and its viewset lists testapp.EmailUser.",
            "The reference broken shows its rows no way - give it shows.",
            "The reference broken opens a mention with '' - one or more signs, no space.",
            "The reference broken opens a mention with '{{x' - {{ opens a variable.",
            "The reference broken opens a mention with 'a b' - one or more signs, no space.",
            "The reference broken closes a mention with }} - it closes a variable.",
            "The reference broken closes a mention with ' ' - one or more signs, no space.",
            "The reference broken closes a mention with '' - one or more signs, no space.",
            "The reference broken searches nothing__x, which testapp.Widget has no field for.",
            "The reference broken fixes filters PersonViewSet doesn't declare: nothing.",
        ]

    def test_a_show_that_s_no_function(self, registry):
        registry["odd"] = type(
            "Odd", (Reference,), {"kind": "odd", "model": Widget, "shows": {"x": "title"}, "search": ["name"]}
        )()

        assert referencing.declaration_problems() == [
            "The reference odd: A show is a function of the row giving its text or a Link - not 'title'."
        ]

    def test_searching_nothing(self, registry, monkeypatch):
        registry["found"] = type(
            "Found",
            (Reference,),
            {"kind": "found", "model": Widget, "shows": {"x": str}, "queryset": lambda self, user: None},
        )()
        monkeypatch.setattr(PersonViewSet, "search_fields", [])

        assert referencing.declaration_problems() == [
            "The reference found finds rows by queryset(user) and searches nothing - give it search.",
            "The reference person searches nothing - give it search, or its viewset search_fields and a SearchFilter "
            "backend.",
        ]

    def test_a_viewset_without_a_search_filter(self, monkeypatch):
        from django_filters.rest_framework import DjangoFilterBackend

        monkeypatch.setattr(PersonViewSet, "filter_backends", [DjangoFilterBackend])

        assert referencing.declaration_problems() == [
            "The reference person searches nothing - give it search, or its viewset search_fields and a SearchFilter "
            "backend."
        ]

    def test_its_viewset_s_own_search_parameter(self, monkeypatch, alice, bob):
        from rest_framework.filters import SearchFilter

        class Asked(SearchFilter):
            search_param = "find"

        monkeypatch.setattr(PersonViewSet, "filter_backends", [Asked])

        assert list(referencing.findable(PERSON, alice, q="bob")) == [bob]

    def test_a_viewset_without_list(self, registry):
        class NoList(PersonViewSet):
            list = None

        registry["nolist"] = type("NoList", (Reference,), {"kind": "nolist", "viewset": NoList, "shows": {"x": str}})()

        assert referencing.declaration_problems() == ["The reference nolist's viewset NoList has no list."]

    def test_filters_without_a_viewset_s_search(self, registry):
        registry["fixed"] = type(
            "Fixed",
            (Reference,),
            {
                "kind": "fixed",
                "model": Widget,
                "shows": {"x": str},
                "search": ["name"],
                "filters": {"a": "b"},
                "queryset": lambda self, user: None,
            },
        )()

        assert referencing.declaration_problems() == [
            "The reference fixed fixes filters, which only a viewset's search has."
        ]

    def test_a_viewset_giving_no_filterset(self, registry, monkeypatch):
        def broken(self, request, queryset, view):
            raise AssertionError("no")

        from django_filters.rest_framework import DjangoFilterBackend

        monkeypatch.setattr(
            DjangoFilterBackend, "get_filterset_class", lambda self, view, queryset: broken(self, None, queryset, view)
        )

        assert referencing.declaration_problems() == ["The reference person's viewset gives no filterset: no"]

    def test_a_viewset_without_django_filter(self, monkeypatch):
        monkeypatch.setattr(PersonViewSet, "filter_backends", [])

        assert referencing.declaration_problems() == [
            "The reference person searches nothing - give it search, or its viewset search_fields and a SearchFilter "
            "backend.",
            "The reference person fixes filters PersonViewSet doesn't declare: is_active.",
        ]

    def test_a_model_found_by_nobody(self, registry):
        registry["bare"] = type("Bare", (Reference,), {"kind": "bare", "model": Widget, "shows": {"x": str}})()

        assert referencing.declaration_problems() == []
        assert referencing.declaration_warnings() == [
            "The reference bare finds nothing for anyone - give it a viewset, or queryset(user)."
        ]

    def test_a_viewset_without_a_queryset(self, registry, monkeypatch):
        class Bare(PersonViewSet):
            queryset = None

        registry["bare"] = type(
            "Bare", (Reference,), {"kind": "bare", "model": get_user_model(), "viewset": Bare, "shows": {"x": str}}
        )()

        assert referencing.declaration_problems() == []

    def test_a_field_s_kinds_and_mentions(self, monkeypatch):
        monkeypatch.setattr(
            FIELD,
            "reference_kinds",
            [
                "nothing",
                Referenced("widget", mention=Mention("::", closes="::Ann")),
                Referenced("person", mention=[Mention("@"), Mention("[", closes="]")], filters={"x": "y"}),
            ],
        )

        assert referencing.field_problems("testapp.Memo.body", FIELD) == [
            "testapp.Memo.body takes the reference 'nothing', which isn't registered.",
            "testapp.Memo.body (person) fixes filters PersonViewSet doesn't declare: x.",
            "testapp.Memo.body closes a mention with '::Ann', which opens one again (::).",
        ]

    def test_a_field_s_own_mentions_are_checked(self, monkeypatch):
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("widget", mention="{{")])

        assert referencing.field_problems("f", FIELD) == ["f (widget) opens a mention with '{{' - {{ opens a variable."]

    def test_a_field_taking_every_kind(self, monkeypatch):
        monkeypatch.setattr(FIELD, "reference_kinds", EVERY_REFERENCE)

        assert referencing.field_problems("f", FIELD) == []

    def test_a_schema_without_the_node(self, monkeypatch):
        from tests.django.apps.common.db.richtext.test_variables import PROSEMIRROR

        monkeypatch.setattr(FIELD, "given_format", PROSEMIRROR)
        monkeypatch.setitem(PROSEMIRROR.names, "reference", "ref")

        assert referencing.field_problems("f", FIELD) == ["f takes references, and its schema has no ref node."]

    def test_a_schema_that_doesn_t_load(self, monkeypatch, settings):
        from isik.django.apps.common.db.richtext import Tiptap

        monkeypatch.setattr(FIELD, "given_format", Tiptap(schema_path="/no/such/file.json"))

        assert referencing.field_problems("f", FIELD) == []

    def test_the_system_check(self, registry):
        from isik.django.apps.common import checks

        registry["bare"] = type("Bare", (Reference,), {"kind": "bare"})()

        found = checks.every_reference_can_work(None)

        hint = "See references.py (isik.django.apps.common.db.richtext)."
        assert [(type(each).__name__, each.id, each.msg, each.hint) for each in found] == [
            (
                "Error",
                "isik.E037",
                "The reference bare names no model - give it model, or a viewset with a queryset.",
                hint,
            ),
            (
                "Warning",
                "isik.W011",
                "The reference bare finds nothing for anyone - give it a viewset, or queryset(user).",
                hint,
            ),
        ]

    def test_the_system_check_with_nothing_imported(self, monkeypatch):
        import sys

        from isik.django.apps.common import checks

        monkeypatch.delitem(sys.modules, "isik.django.apps.common.db.richtext.fields")
        monkeypatch.delitem(sys.modules, "isik.django.apps.common.db.richtext.references")

        assert checks.every_reference_can_work(None) == []

    def test_a_field_with_problems_in_the_system_check(self, monkeypatch):
        from isik.django.apps.common import checks

        monkeypatch.setattr(FIELD, "reference_kinds", ["nothing"])

        assert checks.reference_problems() == [
            "testapp.Memo.body takes the reference 'nothing', which isn't registered."
        ]


class TestEdges:
    def test_a_show_of_a_function_without_a_name_is_labelled_nothing(self):
        assert Show(functools.partial(str)).label == ""

    def test_a_show_linking_elsewhere_is_named(self, registry, gadget):
        registry["widget"].shows = {"link": Show(lambda widget: Link("x", "javascript:x"))}
        try:
            with pytest.raises(ImproperlyConfigured) as refused:
                referencing.shown(registry["widget"], "link", gadget)
        finally:
            del registry["widget"].shows

        assert str(refused.value) == (
            "widget's show link links to 'javascript:x' - a link is an http(s) address or a path of this site."
        )

    def test_searching_each_of_its_fields(self, registry, alice):
        blue = Widget.objects.create(name="Blue", owner=alice)
        red = Widget.objects.create(name="Red", owner=alice)
        registry["widget"].search = ["name", "owner__username"]
        try:
            assert list(referencing.findable(WIDGET, alice, q="blue")) == [blue]
            assert set(referencing.findable(WIDGET, alice, q="ALI")) == {blue, red}
        finally:
            del registry["widget"].search

    def test_an_id_that_s_none_skipped_before_one_that_is(self, alice, gadget):
        assert list(referencing.findable(WIDGET, alice, ids=["nope", str(gadget.pk)])) == [gadget]
        assert WIDGET.resolve(["nope", str(gadget.pk)]) == {str(gadget.pk): gadget}

    def test_its_viewset_is_asked_a_get_with_the_asking_auth(self, monkeypatch, alice):
        seen = []

        def get_queryset(self):
            seen.append((self.request.method, self.request.auth, self.request.user.is_authenticated))
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)
        monkeypatch.setattr(PersonViewSet, "permission_classes", [IsAuthenticatedOrReadOnly])

        assert list(referencing.findable(PERSON, None, auth="token")) == [alice]
        assert "is_staff" in referencing.writer_filters(PERSON, None, auth="key")
        assert seen == [("GET", "token", False), ("GET", "key", False)]

    def test_the_filters_a_writer_may_pass_read_the_asking_address(self, rf, monkeypatch, alice):
        seen = []

        def get_queryset(self):
            seen.append(self.request.path)
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)

        referencing.writer_filters(PERSON, alice, base=rf.get("/v0/references/"))

        assert seen == ["/v0/references/"]

    def test_no_filters_without_a_viewset(self, alice):
        assert referencing.writer_filters(type("Bare", (Reference,), {"model": Widget})(), alice) == {}

    def test_cursors_of_any_pk(self):
        assert referencing.cursor_of("abW") == "YWJX"
        assert referencing.cursor_of("ab") == "YWI"
        assert referencing.after_cursor("YWJX") == "abW"
        assert referencing.after_cursor("YWI") == "ab"
        assert referencing.after_cursor("YQ") == "a"

    def test_a_gone_row_can_t_freeze_though_its_show_needs_no_row(self, registry, gadget):
        registry["widget"].shows = {**WidgetReference.shows, "fixed": lambda widget: "Fixed"}
        try:
            with pytest.raises(ValidationError) as refused:
                Memo(body=body(reference("widget", "gone", "fixed")), published=True).save()
        finally:
            del registry["widget"].shows

        assert [error.code for error in refused.value.error_list] == ["nothing_to_freeze"]

    def test_the_writer_s_rows_are_asked_for_by_id_as_they_asked(self, rf, monkeypatch, alice, gadget):
        other = Widget.objects.create(name="Other", owner=alice)
        asked = []
        found = referencing.findable

        def findable(reference, user, **given):
            asked.append(given)
            return found(reference, user, **given)

        monkeypatch.setattr(referencing, "findable", findable)
        base = rf.get("/memos/")

        referencing.prepared_value(
            FIELD,
            body(reference("widget", other.pk, "link"), reference("widget", gadget.pk, "link")),
            alice,
            auth="token",
            base=base,
        )

        [given] = asked
        assert given["terms"].kind == "widget"
        assert (given["ids"], given["auth"], given["base"]) == (sorted([str(gadget.pk), str(other.pk)]), "token", base)

    def test_a_reader_s_rows_are_asked_for_by_id(self, monkeypatch, alice, gadget):
        asked = []
        found = referencing.findable

        def findable(reference, user, **given):
            asked.append(given)
            return found(reference, user, **given)

        monkeypatch.setattr(referencing, "findable", findable)

        assert WIDGET.visible(alice, [gadget]) == {str(gadget.pk)}
        assert WIDGET.visible(alice, [gadget], auth="token", base="base") == {str(gadget.pk)}
        assert asked == [
            {"ids": [gadget.pk], "auth": None, "base": None},
            {"ids": [gadget.pk], "auth": "token", "base": "base"},
        ]

    def test_a_frozen_show_reads_as_it_froze(self, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Typed")), published=True)

        [read] = FIELD.resolved_references(memo, alice)

        assert (read["text"], read["href"]) == ("Gadget", f"/widgets/{gadget.pk}/")

    def test_markdown_as_its_reader_sees_it(self, alice):
        memo = Memo.objects.create(body=body(reference("person", alice.pk, "name", "Typed")))

        assert FIELD.render_markdown(memo, alice) == "alice"
        assert FIELD.render_markdown(memo) == "Someone"
        assert FIELD.render_text(memo) == "Someone"

    def test_markdown_of_one_inside_a_link_for_readers(self):
        from isik.django.apps.common.db.richtext import markdown
        from isik.django.apps.common.db.richtext.formats import resolve_format

        value = body(
            reference("widget", "1", "link", "Gadget") | {"marks": [{"type": "link", "attrs": {"href": "/x"}}]}
        )

        assert FIELD.format.to_markdown(value["doc"]) == "[Gadget](/x)"
        assert markdown.write(resolve_format(None), value["doc"]) == "[Gadget](/x)"

    def test_every_kind_s_problems(self, registry):
        registry["bare"] = type("Bare", (Reference,), {"kind": "bare"})()
        registry["zero"] = type("Zero", (Reference,), {"kind": "zero", "model": Widget, "search": ["name"]})()

        assert referencing.declaration_problems() == [
            "The reference bare names no model - give it model, or a viewset with a queryset.",
            "The reference zero shows its rows no way - give it shows.",
        ]

    def test_a_viewset_with_no_list_at_all(self, registry):
        class Listless(GenericViewSet):
            queryset = Widget.objects.all()

        registry["listless"] = type(
            "Listless", (Reference,), {"kind": "listless", "viewset": Listless, "shows": {"x": str}}
        )()

        assert referencing.declaration_problems() == ["The reference listless's viewset Listless has no list."]

    def test_a_viewset_with_no_search_fields_at_all(self, registry):
        class Unsearched(mixins.ListModelMixin, GenericViewSet):
            queryset = Widget.objects.all()

        registry["unsearched"] = type(
            "Unsearched", (Reference,), {"kind": "unsearched", "viewset": Unsearched, "shows": {"x": str}}
        )()

        assert referencing.declaration_problems() == [
            "The reference unsearched searches nothing - give it search, or its viewset search_fields and a "
            "SearchFilter backend."
        ]

    def test_filters_with_neither_a_viewset_nor_a_queryset(self, registry):
        registry["fixed"] = type(
            "Fixed",
            (Reference,),
            {"kind": "fixed", "model": Widget, "shows": {"x": str}, "search": ["name"], "filters": {"a": "b"}},
        )()

        assert referencing.declaration_problems() == [
            "The reference fixed fixes filters, which only a viewset's search has."
        ]

    def test_filters_of_a_viewset_listing_by_get_queryset(self, registry):
        class Listed(PersonViewSet):
            queryset = None

            def get_queryset(self):
                return get_user_model().objects.all()

        registry["listed"] = type(
            "Listed",
            (Reference,),
            {"kind": "listed", "model": get_user_model(), "viewset": Listed, "shows": {"x": str}},
        )()
        registry["listed"].filters = {"is_active": "true", "a": "b", "c": "d"}

        assert referencing.declaration_problems() == [
            "The reference listed fixes filters Listed doesn't declare: a, c."
        ]

    def test_filters_of_a_viewset_with_no_queryset_at_all(self, registry):
        class Plain(ViewSet):
            def list(self, request):
                return None

        registry["plain"] = type(
            "Plain",
            (Reference,),
            {"kind": "plain", "model": Widget, "viewset": Plain, "search": ["name"], "shows": {"x": str}},
        )()
        registry["plain"].filters = {"a": "b"}

        assert referencing.declaration_problems() == [
            "The reference plain's viewset gives no filterset: 'Plain' object has no attribute 'filter_backends'"
        ]

    def test_a_field_s_mentions_with_no_opening(self, monkeypatch):
        monkeypatch.setattr(
            FIELD, "reference_kinds", [Referenced("widget", mention=[Mention("", closes="]]"), Mention(None)])]
        )

        assert referencing.field_problems("f", FIELD) == [
            "f (widget) opens a mention with '' - one or more signs, no space.",
            "f (widget) opens a mention with None - one or more signs, no space.",
        ]

    def test_a_closing_opening_two_mentions_again(self, monkeypatch):
        monkeypatch.setattr(
            FIELD, "reference_kinds", [Referenced("widget", mention=[Mention("["), Mention("[[", closes="[[x")])]
        )

        assert referencing.field_problems("f", FIELD) == [
            "f closes a mention with '[[x', which opens one again ([, [[)."
        ]

    def test_a_field_s_kinds_as_given(self):
        from isik.django.apps.common.db.richtext.fields import RichTextField

        assert RichTextField(references=EVERY_REFERENCE).reference_kinds == EVERY_REFERENCE
        assert RichTextField(references=("widget",)).reference_kinds == ["widget"]
        assert RichTextField(references=("widget",)).takes_references is True
        assert RichTextField().takes_references is False
        assert RichTextField(snapshot_when=bool).freezes is False

    def test_a_prepared_reference_keeps_what_it_names(self, alice, gadget):
        value = body(reference("widget", gadget.pk, "link", "Typed"))

        assert referencing.prepared_value(FIELD, value, alice) == body(reference("widget", gadget.pk, "link", "Gadget"))

    def test_a_refusal_of_an_id_with_a_percent_sign(self, alice):
        with pytest.raises(ValidationError) as refused:
            referencing.prepared_value(FIELD, body(reference("widget", "50%", "link")), alice)

        assert refused.value.messages == ["There's no widget 50% to name."]


def test_the_connection_is_postgres():
    # Searching uses icontains, which every backend has - this suite's is Postgres.
    assert connection.vendor == "postgresql"


class TestWhere:
    def test_a_row_is_read_in_its_where_each_where_once(self, wheres, inside, alice, gadget):
        memos = [Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Old"))) for _each in range(3)]
        wheres.update({str(memos[0].pk): "a", str(memos[1].pk): "b", str(memos[2].pk): "a"})
        inside.clear()

        page = referencing.resolve_page([(FIELD, memo) for memo in memos], alice)

        assert [read[0]["text"] for read in page] == ["Gadget"] * 3
        assert [where for what, where in inside if what == "widget.resolve"] == ["a", "b"]
        assert {where for what, where in inside if what in ("widget.visible", "shown")} == {"a", "b"}
        assert None not in {where for _what, where in inside}

    def test_a_gone_where_reads_each_text_as_stored_unlinked(self, wheres, inside, alice, gadget):
        memo = Memo.objects.create(
            body=body(reference("widget", gadget.pk, "link", "Old"), reference("person", alice.pk, "name", "alice"))
        )
        wheres[str(memo.pk)] = "gone"
        inside.clear()

        assert FIELD.resolved_references(memo, alice) == [
            {"kind": "widget", "id": str(gadget.pk), "show": "link", "text": "Old", "href": None, "hidden": False},
            {"kind": "person", "id": str(alice.pk), "show": "name", "text": "Someone", "href": None, "hidden": True},
        ]
        assert inside == []

    def test_a_gone_where_yields_false(self, wheres):
        with referencing.targets_in("gone") as there:
            assert there is False

    def test_a_row_of_no_where_reads_where_the_code_is(self, wheres, inside, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Old")))
        inside.clear()

        assert FIELD.resolved_references(memo, alice)[0]["text"] == "Gadget"
        assert {where for _what, where in inside} == {None}
        assert referencing.where_of(None) is None

    def test_unset_a_row_has_no_where(self, gadget):
        assert referencing.where_of(Memo(body=None)) is None

    def test_saving_finds_in_the_rows_where(self, wheres, inside, alice, gadget):
        memo = Memo(body=None)
        wheres[str(memo.pk)] = "a"
        value = body(reference("widget", gadget.pk, "link", "x"))

        assert texts(referencing.prepared_value(FIELD, value, alice, row=memo)) == ["Gadget"]
        assert {where for _what, where in inside} == {"a"}

    def test_saving_in_a_gone_where_keeps_what_it_held_and_refuses_the_new(self, wheres, alice, gadget):
        memo = Memo(body=None)
        wheres[str(memo.pk)] = "gone"
        stored = body(reference("widget", gadget.pk, "link", "Old"))

        kept = referencing.prepared_value(FIELD, stored, alice, stored=stored, row=memo)
        with pytest.raises(ValidationError) as refused:
            referencing.prepared_value(FIELD, stored, alice, row=memo)

        assert texts(kept) == ["Old"]
        assert [error.code for error in refused.value.error_list] == ["reference_not_found"]

    def test_freezing_resolves_in_the_rows_where(self, wheres, inside, alice, gadget):
        memo = Memo(body=body(reference("widget", gadget.pk, "link", "x")))
        wheres[str(memo.pk)] = "a"

        assert [each["text"] for each in referencing.frozen_references(FIELD, memo)] == ["Gadget"]
        assert [where for what, where in inside if what == "widget.resolve"] == ["a"]
        wheres[str(memo.pk)] = "gone"
        with pytest.raises(ValidationError) as refused:
            referencing.frozen_references(FIELD, memo)
        assert [error.code for error in refused.value.error_list] == ["nothing_to_freeze"]


class TestWhereChecks:
    @pytest.mark.parametrize(
        ("given", "problems"),
        [
            ({"REFERENCES_WHERE": len, "REFERENCES_ENTER": "contextlib.nullcontext"}, []),
            ({}, []),
            (
                {"REFERENCES_WHERE": len},
                ["ISIK['DJANGO']['RICHTEXT'] gives REFERENCES_WHERE and no REFERENCES_ENTER to read there."],
            ),
            ({"REFERENCES_ENTER": len}, []),
            (
                {"REFERENCES_WHERE": "nowhere.at_all", "REFERENCES_ENTER": 3},
                [
                    "ISIK['DJANGO']['RICHTEXT']['REFERENCES_WHERE'] can't be imported.",
                    "ISIK['DJANGO']['RICHTEXT']['REFERENCES_ENTER'] isn't callable.",
                ],
            ),
            (
                {"REFERENCES_WHERE": len, "REFERENCES_ENTER": "nowhere.at_all"},
                ["ISIK['DJANGO']['RICHTEXT']['REFERENCES_ENTER'] can't be imported."],
            ),
        ],
    )
    def test_the_settings(self, settings, given, problems):
        areas = isik_areas(settings)
        areas.RICHTEXT = {**areas.RICHTEXT, **given}

        assert referencing.where_problems() == problems
        assert referencing.declaration_problems() == problems
