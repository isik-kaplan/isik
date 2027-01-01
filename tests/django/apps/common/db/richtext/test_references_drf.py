"""References over REST - the rich text serializer field refusing and rewriting them, and the picker's endpoints."""

from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.request import ForcedAuthentication, Request
from rest_framework.test import APIClient, APIRequestFactory

from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.common.db.richtext.drf import (
    RichTextModelSerializerMixin,
    RichTextReferencesField,
    RichTextSerializerField,
    refused_items,
)
from isik.django.apps.common.db.richtext.references import Referenced
from isik.django.apps.common.db.richtext.references_drf import ReferenceViewSet
from tests.testapp.models import Memo, Widget
from tests.testapp.references import PersonViewSet


FIELD = Memo._meta.get_field("body")


def reference(kind, id, show, text=None):
    return {"type": "reference", "attrs": {"kind": kind, "id": str(id), "show": show, "text": text}}


def body(*inline):
    return {"format": "tiptap", "doc": {"type": "doc", "content": [{"type": "paragraph", "content": list(inline)}]}}


def texts(value):
    return [node["attrs"]["text"] for node in referencing.nodes_of(value["doc"], "reference")]


class MemoSerializer(RichTextModelSerializerMixin, serializers.ModelSerializer):
    references = RichTextReferencesField("body")

    class Meta:
        model = Memo
        fields = ["id", "body", "references", "published"]


@pytest.fixture
def alice(db):
    return get_user_model().objects.create(username="alice", email="alice@example.com")


@pytest.fixture
def bob(db):
    return get_user_model().objects.create(username="bob", email="bob@example.com")


@pytest.fixture
def gadget(alice):
    return Widget.objects.create(name="Gadget", count=3, owner=alice)


def asked_by(user):
    request = APIRequestFactory().post("/memos/")
    request.user = user
    request.auth = None
    request._request = request
    return {"request": request}


@pytest.mark.django_db
class TestTheSerializerField:
    def test_saving_writes_each_text(self, alice, gadget):
        given = MemoSerializer(
            data={"body": body(reference("widget", gadget.pk, "link", "Forged"))}, context=asked_by(alice)
        )

        assert given.is_valid(), given.errors
        memo = given.save()

        assert texts(memo.body) == ["Gadget"]

    def test_naming_a_row_the_writer_may_not_find(self, bob, gadget):
        given = MemoSerializer(data={"body": body(reference("widget", gadget.pk, "link"))}, context=asked_by(bob))

        assert not given.is_valid()
        assert given.errors["body"] == [
            {
                "message": f"There's no widget {gadget.pk} to name.",
                "code": "reference_not_found",
                "kind": "widget",
                "id": str(gadget.pk),
            }
        ]

    def test_a_node_it_refuses(self):
        given = MemoSerializer(data={"body": body(reference("widget", "1", "name"))}, context={})

        assert not given.is_valid()
        assert given.errors["body"] == [
            {
                "message": "A widget is shown no way called 'name'.",
                "code": "unknown_show",
                "kind": "widget",
                "id": "1",
                "show": "name",
            }
        ]

    def test_without_a_request_nobody_finds_anything(self, gadget):
        given = MemoSerializer(data={"body": body(reference("widget", gadget.pk, "link"))}, context={})

        assert not given.is_valid()
        assert given.errors["body"][0]["code"] == "reference_not_found"

    def test_editing_keeps_one_already_named(self, bob, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Gadget")))
        given = MemoSerializer(
            memo, data={"body": body(reference("widget", gadget.pk, "link", "Forged"))}, context=asked_by(bob)
        )

        assert given.is_valid(), given.errors
        assert texts(given.save().body) == ["Gadget"]

    def test_reading_as_one_who_may_find_them(self, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Gadget")))

        read = MemoSerializer(memo, context=asked_by(alice)).data

        assert texts(read["body"]) == ["Gadget"]
        assert read["references"] == [
            {
                "kind": "widget",
                "id": str(gadget.pk),
                "show": "link",
                "text": "Gadget",
                "href": f"/widgets/{gadget.pk}/",
                "hidden": False,
            }
        ]

    def test_a_hidden_one_s_text_never_leaves(self, bob):
        memo = Memo.objects.create(body=body(reference("person", bob.pk, "name", "bob")))

        read = MemoSerializer(memo, context={}).data

        assert texts(read["body"]) == ["Someone"]
        assert read["references"][0]["hidden"] is True

    def test_each_row_its_own(self, alice, bob, django_assert_num_queries):
        memos = [
            Memo.objects.create(body=body(reference("person", alice.pk, "name", "alice"))),
            Memo.objects.create(body=body(reference("person", bob.pk, "name", "bob"))),
            Memo.objects.create(),
        ]

        read = MemoSerializer(memos, many=True, context=asked_by(alice)).data

        assert [texts(each["body"]) if each["body"] else None for each in read] == [["alice"], ["bob"], None]
        assert [len(each["references"]) for each in read] == [1, 1, 0]

    def test_a_field_taking_none_reads_as_stored(self):
        from tests.testapp.models import Notice

        class NoticeSerializer(RichTextModelSerializerMixin, serializers.ModelSerializer):
            class Meta:
                model = Notice
                fields = ["body"]

        notice = Notice.objects.create(body=body({"type": "text", "text": "Hi"}))

        assert NoticeSerializer(notice).data["body"] == notice.body

    def test_read_once_for_both_fields(self, alice, gadget, django_assert_num_queries):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Gadget")))

        with django_assert_num_queries(2):
            assert MemoSerializer(memo, context=asked_by(alice)).data["references"]

    def test_its_viewset_reads_the_asking_request(self, alice, bob, monkeypatch):
        from isik.django.apps.common.db.richtext.drf import read_references

        seen = []

        def get_queryset(self):
            seen.append((self.request.tenant, self.request.auth))
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)
        context = asked_by(alice)
        context["request"].tenant, context["request"].auth = "acme", "token"
        memos = [Memo.objects.create(body=body(reference("person", each.pk, "name", "x"))) for each in (alice, bob)]

        reads = [
            read_references(FIELD, memos[0], body(reference("person", bob.pk, "name")), context, page=[memos[0]]),
            MemoSerializer(memos[0], context=context).data,
            MemoSerializer(memos, many=True, context=context).data,
            read_references(FIELD, None, body(reference("person", bob.pk, "name")), context),
            FIELD.resolved_references(memos[1], alice, auth="token", base=context["request"]),
        ]

        assert all(reads)
        assert seen == [("acme", "token")] * 6

    def test_a_value_no_row_holds(self, alice, gadget):
        assert referencing.resolved_references(FIELD, None, alice, body(reference("widget", gadget.pk, "link")))

        from isik.django.apps.common.db.richtext.drf import read_references

        assert (
            read_references(FIELD, None, body(reference("widget", gadget.pk, "link")), asked_by(alice))[0]["text"]
            == "Gadget"
        )

    def test_refusals_as_items(self):
        from django.core.exceptions import ValidationError

        refused = ValidationError(
            [ValidationError("plain"), ValidationError("Kind %(kind)s", code="x", params={"kind": "a", "id": "1"})]
        )

        assert refused_items(refused) == ["plain", {"message": "Kind a", "code": "x", "kind": "a", "id": "1"}]

    def test_saving_asks_as_the_request_asks(self, monkeypatch, alice, gadget):
        asked = []
        prepared = referencing.prepared_value

        def prepared_value(field, value, user, **given):
            asked.append((user, given))
            return prepared(field, value, user, **given)

        monkeypatch.setattr(referencing, "prepared_value", prepared_value)
        http = APIRequestFactory().post("/memos/")
        request = Request(http, authenticators=[ForcedAuthentication(alice, "token")])
        value = body(reference("widget", gadget.pk, "link"))
        memo = Memo.objects.create(body=value)

        assert MemoSerializer(data={"body": value}, context={"request": request}).is_valid()
        assert MemoSerializer(memo, data={"body": value}, context={"request": request}).is_valid()
        assert MemoSerializer(
            SimpleNamespace(body=value), data={"body": value}, context={"request": request}
        ).is_valid()

        assert asked == [
            (alice, {"stored": None, "auth": "token", "base": http, "row": None}),
            (alice, {"stored": value, "auth": "token", "base": http, "row": memo}),
            (alice, {"stored": None, "auth": "token", "base": http, "row": None}),
        ]

    def test_a_frozen_row_reads_as_it_froze(self, alice, gadget):
        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link", "Gadget")), published=True)
        gadget.name = "Renamed"
        gadget.save()

        read = MemoSerializer(memo, context=asked_by(alice)).data

        assert texts(read["body"]) == ["Gadget"]
        assert read["references"][0]["text"] == "Gadget"

    def test_a_field_on_its_own(self):
        value = body({"type": "text", "text": "Hi"})

        assert RichTextSerializerField(model_field=FIELD).run_validation(value) == value

    def test_each_reader_and_each_value_read_anew(self, alice, bob):
        memo = Memo.objects.create(body=body(reference("person", alice.pk, "name", "Typed")))

        assert texts(MemoSerializer(memo, context=asked_by(alice)).data["body"]) == ["alice"]
        assert texts(MemoSerializer(memo, context={}).data["body"]) == ["Someone"]
        memo.body = body(reference("person", bob.pk, "name", "Typed"))
        assert texts(MemoSerializer(memo, context=asked_by(alice)).data["body"]) == ["bob"]

    def test_a_value_read_from_no_row(self, alice, gadget):
        class BodySerializer(RichTextModelSerializerMixin, serializers.ModelSerializer):
            class Meta:
                model = Memo
                fields = ["body"]

        read = BodySerializer({"body": body(reference("widget", gadget.pk, "link"))}, context=asked_by(alice)).data

        assert texts(read["body"]) == ["Gadget"]

    def test_the_references_field_takes_a_field_s_options(self):
        assert RichTextReferencesField("body", help_text="Its references").help_text == "Its references"

    def test_a_refusal_s_message_formatted_once(self):
        from django.core.exceptions import ValidationError

        refused = ValidationError(
            "There's no %(kind)s %(id)s.", code="x", params={"kind": "w", "id": "50%", "show": "s", "field": "body"}
        )

        assert refused_items(refused) == [
            {"message": "There's no w 50%.", "code": "x", "kind": "w", "id": "50%", "show": "s"}
        ]


@pytest.mark.django_db
class TestTheEndpoints:
    @pytest.fixture(autouse=True)
    def routed(self, settings):
        settings.ROOT_URLCONF = "tests.testapp.reference_urls"

    def client(self, user):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    def test_the_kinds(self, alice):
        answer = self.client(alice).get("/references/", {"field": "testapp.Memo.body"})

        assert answer.status_code == 200
        assert answer.json() == [
            {
                "kind": "widget",
                "label": "Widget",
                "mentions": [{"opens": "@", "closes": None}],
                "typed": [{"pattern": "W-([0-9]{1,})"}],
                "shows": [
                    {"key": "link", "label": "Name, linked"},
                    {"key": "count", "label": "Count"},
                    {"key": "live", "label": "Name"},
                ],
                "filters": [],
            },
            {
                "kind": "person",
                "label": "Person",
                "mentions": [{"opens": "@", "closes": None}, {"opens": "[[", "closes": "]]"}],
                "typed": [{"pattern": "~[a-z]{1,}"}],
                "shows": [{"key": "name", "label": "<lambda>"}, {"key": "profile", "label": "Profile"}],
                "filters": [
                    {
                        "name": "is_staff",
                        "label": "Staff status",
                        "type": "boolean",
                        "multiple": False,
                        "choices": None,
                    },
                    {
                        "name": "date_joined__gte",
                        "label": "Date joined is greater than or equal to",
                        "type": "text",
                        "multiple": False,
                        "choices": None,
                    },
                ],
            },
        ]

    def test_a_kind_its_viewset_refuses_is_left_out(self, monkeypatch, alice):
        def initial(self, request):
            raise NotFound()

        monkeypatch.setattr(PersonViewSet, "initial", initial)

        answer = self.client(alice).get("/references/", {"field": "testapp.Memo.body"})

        assert [each["kind"] for each in answer.json()] == ["widget"]

    def test_signed_in_only(self):
        assert self.client(None).get("/references/", {"field": "testapp.Memo.body"}).status_code in (401, 403)

    @pytest.mark.parametrize(
        "field",
        ["", "testapp.Memo", "testapp.Memo.published", "testapp.Notice.body", "no.Such.body", "testapp.Memo.nothing"],
    )
    def test_a_field_that_takes_none(self, alice, field):
        answer = self.client(alice).get("/references/", {"field": field})

        assert answer.status_code == 400
        assert answer.json()["field"] == [f"{field!r} is no rich text field taking references."]

    def test_searching(self, alice, bob, gadget):
        Widget.objects.create(name="Other", owner=bob)

        answer = self.client(alice).get("/references/search/", {"field": "testapp.Memo.body", "q": "a"})

        assert answer.status_code == 200
        groups = answer.json()["groups"]
        assert [group["kind"] for group in groups] == ["widget", "person"]
        assert groups[0]["results"] == [{"id": str(gadget.pk), "text": "Gadget"}]
        assert groups[0]["next"] is None
        assert groups[0]["label"] == "Widget"
        assert groups[0]["shows"][0] == {"key": "link", "label": "Name, linked"}
        assert sorted(each["text"] for each in groups[1]["results"]) == ["alice", "bob"]
        assert {each["hint"] for each in groups[1]["results"]} == {"alice@example.com", "bob@example.com"}

    def test_a_result_without_a_hint(self, alice):
        get_user_model().objects.create(username="carol", email="")

        answer = self.client(alice).get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": "person", "q": "carol"}
        )

        assert answer.json()["groups"][0]["results"][0].keys() == {"id", "text"}

    def test_paging_one_kind(self, alice):
        made = sorted((Widget.objects.create(name=f"W{each}", owner=alice) for each in range(5)), key=lambda w: w.pk)
        client = self.client(alice)

        first = client.get("/references/search/", {"field": "testapp.Memo.body", "kind": "widget"}).json()["groups"][0]
        second = client.get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": "widget", "cursor": first["next"]}
        ).json()["groups"][0]
        third = client.get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": "widget", "cursor": second["next"]}
        ).json()["groups"][0]

        assert [each["id"] for each in first["results"] + second["results"] + third["results"]] == [
            str(widget.pk) for widget in made
        ]
        assert third["next"] is None

    def test_a_page_exactly_full(self, alice):
        for each in range(2):
            Widget.objects.create(name=f"W{each}", owner=alice)

        group = self.client(alice).get("/references/search/", {"field": "testapp.Memo.body", "kind": "widget"}).json()

        assert group["groups"][0]["next"] is None

    def test_a_cursor_pages_one_kind(self, alice):
        answer = self.client(alice).get("/references/search/", {"field": "testapp.Memo.body", "cursor": "x"})

        assert answer.status_code == 400
        assert answer.json() == {"cursor": ["A cursor pages one kind - name exactly one."]}

    @pytest.mark.parametrize("cursor", ["x", "_w"])
    def test_a_cursor_that_s_none(self, alice, cursor):
        answer = self.client(alice).get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": "widget", "cursor": cursor}
        )

        assert answer.status_code == 400
        assert answer.json() == {"cursor": ["That's no cursor."]}

    def test_a_kind_the_field_doesn_t_take(self, alice):
        answer = self.client(alice).get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": ["widget", "thing", "other"]}
        )

        assert answer.status_code == 400
        assert answer.json() == {"kind": ["body takes no reference of thing, other."]}

    def test_a_kind_the_writer_may_not_list_is_an_empty_group(self, monkeypatch, alice):
        def initial(self, request):
            raise NotFound()

        monkeypatch.setattr(PersonViewSet, "initial", initial)

        answer = self.client(alice).get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": "person", "person.is_staff": "true"}
        )

        assert answer.json() == {
            "groups": [
                {
                    "kind": "person",
                    "label": "Person",
                    "shows": [{"key": "name", "label": "<lambda>"}, {"key": "profile", "label": "Profile"}],
                    "results": [],
                    "next": None,
                }
            ]
        }

    def test_filters_per_kind(self, alice, bob):
        bob.is_staff = True
        bob.save()

        answer = self.client(alice).get(
            "/references/search/", {"field": "testapp.Memo.body", "kind": "person", "person.is_staff": "true"}
        )

        assert [each["text"] for each in answer.json()["groups"][0]["results"]] == ["bob"]

    @pytest.mark.parametrize("name", ["person.is_active", "person.nothing", "widget.name"])
    def test_a_filter_the_kind_doesn_t_list(self, alice, name):
        answer = self.client(alice).get("/references/search/", {"field": "testapp.Memo.body", name: "x"})

        assert answer.status_code == 400
        kind, filter = name.split(".")
        assert answer.json() == {name: [f"{kind} has no filter {filter}."]}

    def test_a_page_size_is_needed(self, alice, settings):
        from rest_framework import settings as drf_settings

        drf_settings.api_settings.reload()
        view = ReferenceViewSet.as_view({"get": "search"})
        request = APIRequestFactory().get("/references/search/", {"field": "testapp.Memo.body"})
        request.user = alice

        from rest_framework.test import force_authenticate

        force_authenticate(request, alice)
        with pytest.raises(ImproperlyConfigured) as refused:
            view(request)

        assert str(refused.value) == "ReferenceViewSet pages its search by page_size, else DRF's PAGE_SIZE - set one."

    def test_drf_s_page_size(self, alice, settings):
        from rest_framework import settings as drf_settings
        from rest_framework.test import force_authenticate

        settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "PAGE_SIZE": 1}
        drf_settings.api_settings.reload()
        try:
            for each in range(2):
                Widget.objects.create(name=f"W{each}", owner=alice)
            request = APIRequestFactory().get("/references/search/", {"field": "testapp.Memo.body", "kind": "widget"})
            force_authenticate(request, alice)

            answer = ReferenceViewSet.as_view({"get": "search"})(request)
        finally:
            settings.REST_FRAMEWORK = {k: v for k, v in settings.REST_FRAMEWORK.items() if k != "PAGE_SIZE"}
            drf_settings.api_settings.reload()

        assert len(answer.data["groups"][0]["results"]) == 1
        assert answer.data["groups"][0]["next"] is not None

    def test_one_target(self, alice, gadget):
        answer = self.client(alice).get(f"/references/widget/{gadget.pk}/", {"field": "testapp.Memo.body"})

        assert answer.status_code == 200
        assert answer.json() == {
            "shows": [
                {"key": "link", "label": "Name, linked", "text": "Gadget", "href": f"/widgets/{gadget.pk}/"},
                {"key": "count", "label": "Count", "text": "3", "href": None},
                {"key": "live", "label": "Name", "text": "Gadget", "href": None},
            ]
        }

    def test_one_with_nothing_to_show_yet(self, alice):
        widget = Widget.objects.create(name="Empty", count=0, owner=alice)

        shows = self.client(alice).get(f"/references/widget/{widget.pk}/", {"field": "testapp.Memo.body"}).json()

        assert shows["shows"][1] == {"key": "count", "label": "Count", "text": None, "href": None}

    def test_one_the_writer_may_not_find(self, bob, gadget):
        assert (
            self.client(bob).get(f"/references/widget/{gadget.pk}/", {"field": "testapp.Memo.body"}).status_code == 404
        )

    def test_one_of_a_kind_the_field_doesn_t_take(self, alice, gadget):
        answer = self.client(alice).get(f"/references/thing/{gadget.pk}/", {"field": "testapp.Memo.body"})

        assert answer.status_code == 404

    def test_a_field_s_own_terms(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("widget", narrow=lambda rows, user: rows.none())])

        answer = self.client(alice).get(f"/references/widget/{gadget.pk}/", {"field": "testapp.Memo.body"})

        assert answer.status_code == 404

    def test_a_user_who_s_anonymous(self, gadget):
        view = ReferenceViewSet()
        view.request = type("Request", (), {"query_params": {"field": "testapp.Memo.body"}})()

        assert view._field() is FIELD
        assert referencing.findable(referencing.references["widget"], AnonymousUser()).count() == 0

    def test_searching_by_a_field_s_terms(self, monkeypatch, alice, bob):
        bob.is_staff = True
        bob.save()
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("person", filters={"is_staff": "false"})])

        answer = self.client(alice).get("/references/search/", {"field": "testapp.Memo.body"})

        assert [each["text"] for each in answer.json()["groups"][0]["results"]] == ["alice"]

    def test_a_kind_left_out_before_another(self, monkeypatch, alice, gadget):
        def initial(self, request):
            raise NotFound()

        monkeypatch.setattr(PersonViewSet, "initial", initial)
        monkeypatch.setattr(FIELD, "reference_kinds", ["person", "widget"])
        client = self.client(alice)

        kinds = client.get("/references/", {"field": "testapp.Memo.body"}).json()
        groups = client.get("/references/search/", {"field": "testapp.Memo.body"}).json()["groups"]

        assert [each["kind"] for each in kinds] == ["widget"]
        assert [(group["kind"], [each["id"] for each in group["results"]]) for group in groups] == [
            ("person", []),
            ("widget", [str(gadget.pk)]),
        ]

    def test_a_field_s_fixed_filters(self, monkeypatch, alice):
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("person", filters={"is_staff": "false"})])
        client = self.client(alice)

        kinds = client.get("/references/", {"field": "testapp.Memo.body"}).json()
        refused = client.get("/references/search/", {"field": "testapp.Memo.body", "person.is_staff": "true"})

        assert [each["name"] for each in kinds[0]["filters"]] == ["date_joined__gte"]
        assert refused.json() == {"person.is_staff": ["person has no filter is_staff."]}

    def test_a_filter_name_with_a_dot(self, alice):
        answer = self.client(alice).get("/references/search/", {"field": "testapp.Memo.body", "person.a.b": "x"})

        assert answer.status_code == 400
        assert answer.json() == {"person.a.b": ["person has no filter a.b."]}

    def test_its_viewsets_asked_as_the_request_asks(self, monkeypatch, alice):
        seen = []

        def get_queryset(self):
            seen.append((self.request.path, self.request.auth))
            return get_user_model().objects.all()

        monkeypatch.setattr(PersonViewSet, "get_queryset", get_queryset)
        client = APIClient()
        client.force_authenticate(alice, token="token")

        client.get("/references/", {"field": "testapp.Memo.body"})
        client.get("/references/search/", {"field": "testapp.Memo.body", "kind": "person"})
        client.get(f"/references/person/{alice.pk}/", {"field": "testapp.Memo.body"})

        assert seen == [
            ("/references/", "token"),
            ("/references/search/", "token"),
            ("/references/search/", "token"),
            (f"/references/person/{alice.pk}/", "token"),
        ]

    def test_one_target_among_others(self, alice, gadget):
        other = Widget.objects.create(name="Other", owner=alice)
        asked = max(gadget, other, key=lambda widget: str(widget.pk))

        answer = self.client(alice).get(f"/references/widget/{asked.pk}/", {"field": "testapp.Memo.body"})

        assert answer.json()["shows"][0]["text"] == asked.name


@pytest.mark.django_db
class TestAPage:
    """A list's rows read together: each kind found and checked once for the page, however many rows it has."""

    def page(self, alice, bob, size):
        Memo.objects.all().delete()
        for number in range(size):
            widget = Widget.objects.create(name=f"W{number}", owner=alice)
            Memo.objects.create(
                body=body(reference("widget", widget.pk, "link"), reference("person", bob.pk, "name")),
                published=number % 2 == 0,
            )
        return Memo.objects.order_by("pk")

    def queries(self, alice, rows):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            read = MemoSerializer(rows, many=True, context=asked_by(alice)).data
        return len(captured), read

    @pytest.mark.parametrize("as_list", [True, False], ids=["a list", "a queryset"])
    def test_the_same_for_two_rows_and_ten(self, alice, bob, as_list):
        counts = []
        for size in (2, 10):
            rows = self.page(alice, bob, size)
            count, read = self.queries(alice, list(rows) if as_list else rows)
            counts.append(count)
            assert [each["references"][0]["text"] for each in read] == [f"W{number}" for number in range(size)]
            assert all(texts(each["body"]) == [f"W{number}", "bob"] for number, each in enumerate(read))
        assert counts[0] == counts[1]

    def test_its_references_alone_the_same_for_two_rows_and_ten(self, alice, bob):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        class ReferencesAlone(RichTextModelSerializerMixin, serializers.ModelSerializer):
            references = RichTextReferencesField("body")

            class Meta:
                model = Memo
                fields = ["references"]

        counts = []
        for size in (2, 10):
            rows = list(self.page(alice, bob, size))
            with CaptureQueriesContext(connection) as captured:
                read = ReferencesAlone(rows, many=True, context=asked_by(alice)).data
            counts.append(len(captured))
            assert [each["references"][0]["text"] for each in read] == [f"W{number}" for number in range(size)]
        assert counts[0] == counts[1]

    def test_saved_as_the_asking_person(self, alice, gadget):
        from isik.django.apps.references.models import ReferenceUse

        given = MemoSerializer(data={"body": body(reference("widget", gadget.pk, "link"))}, context=asked_by(alice))
        assert given.is_valid()

        given.save()

        assert list(ReferenceUse.objects.values_list("named_by_id", flat=True)) == [str(alice.pk)]

    def test_a_list_serializer_of_the_project_s_own(self, alice, bob):
        class Listing(serializers.ListSerializer):
            pass

        class Listed(MemoSerializer):
            class Meta(MemoSerializer.Meta):
                list_serializer_class = Listing

        rows = list(self.page(alice, bob, 3))

        read = Listed(rows, many=True, context=asked_by(alice)).data

        assert [each["references"][0]["text"] for each in read] == ["W0", "W1", "W2"]

    def test_a_manager_s_rows_each_their_own(self, alice, bob):
        self.page(alice, bob, 2)

        read = MemoSerializer(Memo.objects, many=True, context=asked_by(alice)).data

        assert sorted(each["references"][0]["text"] for each in read) == ["W0", "W1"]

    def test_a_visible_to_of_a_kind_s_own_asked_of_each(self, monkeypatch, alice, bob):
        from tests.testapp.references import WidgetReference

        asked = []

        def visible_to(self, reader, target):
            asked.append(target.name)
            return target.name != "W1"

        monkeypatch.setattr(WidgetReference, "visible_to", visible_to)
        monkeypatch.setattr(WidgetReference, "hidden_text", "Hidden")
        rows = list(self.page(alice, bob, 3))

        read = MemoSerializer(rows, many=True, context=asked_by(alice)).data

        assert sorted(asked) == ["W0", "W1", "W2"]
        assert [each["references"][0]["text"] for each in read] == ["W0", "Hidden", "W2"]

    def test_a_row_outside_its_page_read_alone(self, alice, gadget):
        from isik.django.apps.common.db.richtext.drf import read_references

        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link")))
        other = Memo.objects.create(body=body(reference("widget", gadget.pk, "count")))

        [read] = read_references(FIELD, memo, memo.body, asked_by(alice), page=[other])

        assert read["text"] == "Gadget"
        assert not hasattr(other, "_isik_read_references")

    def test_a_value_other_than_its_row_s_read_for_itself(self, alice, gadget):
        from isik.django.apps.common.db.richtext.drf import read_references

        memo = Memo.objects.create(body=body(reference("widget", gadget.pk, "link")))
        given = body(reference("widget", gadget.pk, "count"))

        [read] = read_references(FIELD, memo, given, asked_by(alice), page=[memo])

        assert read["text"] == "3"
        assert memo._isik_read_references[("body", alice.pk)][0] is given

    def test_a_row_already_read_isnt_read_again(self, alice, gadget, django_assert_max_num_queries):
        from isik.django.apps.common.db.richtext.drf import read_references

        named = Memo.objects.create(body=body(reference("widget", gadget.pk, "link")))
        other = Memo.objects.create(body=body(reference("person", alice.pk, "name")))
        read_references(FIELD, named, named.body, asked_by(alice))

        with django_assert_max_num_queries(10) as asked:
            [read] = read_references(FIELD, other, other.body, asked_by(alice), page=[named, other])

        assert read["text"] == "alice"
        assert not [each for each in asked.captured_queries if Widget._meta.db_table in each["sql"]]

    def test_a_value_other_than_its_row_s_read_in_its_language(self, monkeypatch, alice, gadget):
        from django.utils import translation

        from isik.django.apps.common.db.richtext.drf import read_references
        from tests.testapp.models import WidgetNote
        from tests.testapp.references import WidgetReference

        monkeypatch.setattr(
            WidgetReference, "shows", {**WidgetReference.shows, "spoken": lambda w: translation.get_language()}
        )
        note = WidgetNote.objects.create(
            widget=gadget, language="tr", body=body(reference("widget", gadget.pk, "link"))
        )
        field = WidgetNote._meta.get_field("body")

        with translation.override("en"):
            [read] = read_references(field, note, body(reference("widget", gadget.pk, "spoken")), asked_by(alice))

        assert read["text"] == "tr"

    def test_each_row_in_its_own_language(self, monkeypatch, alice, gadget):
        from django.utils import translation

        from tests.testapp.models import WidgetNote
        from tests.testapp.references import WidgetReference

        monkeypatch.setattr(
            WidgetReference, "shows", {**WidgetReference.shows, "spoken": lambda w: translation.get_language()}
        )
        notes = [
            WidgetNote.objects.create(
                widget=gadget, language=language, body=body(reference("widget", gadget.pk, "spoken"))
            )
            for language in ("tr", "de")
        ]
        field = WidgetNote._meta.get_field("body")

        with translation.override("en"):
            page = referencing.resolve_page([(field, note) for note in notes], alice)

        assert [read["text"] for [read] in page] == ["tr", "de"]

    def test_nothing_named_asks_nothing(self, alice, django_assert_num_queries):
        with django_assert_num_queries(0):
            assert referencing.resolve_page([(FIELD, Memo())], alice) == [[]]


@pytest.mark.django_db
def test_a_refusal_through_a_view_with_isik_s_exception_handler(settings, alice):
    from rest_framework import settings as drf_settings
    from rest_framework import viewsets
    from rest_framework.test import force_authenticate

    class MemoViewSet(viewsets.ModelViewSet):
        queryset = Memo.objects.all()
        serializer_class = MemoSerializer

    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "EXCEPTION_HANDLER": "isik.django.drf.error_handling.exception_handler",
    }
    drf_settings.api_settings.reload()
    try:
        request = APIRequestFactory().post("/memos/", {"body": body(reference("widget", "50%", "link"))}, format="json")
        force_authenticate(request, alice)
        answer = MemoViewSet.as_view({"post": "create"})(request)
    finally:
        settings.REST_FRAMEWORK = {k: v for k, v in settings.REST_FRAMEWORK.items() if k != "EXCEPTION_HANDLER"}
        drf_settings.api_settings.reload()

    assert answer.status_code == 400
    assert answer.data == {
        "body": [
            {"message": "There's no widget 50% to name.", "code": "reference_not_found", "kind": "widget", "id": "50%"}
        ]
    }


def test_its_schema_names_each_endpoint_without_a_warning(capsys):
    from drf_spectacular.drainage import GENERATOR_STATS
    from drf_spectacular.generators import SchemaGenerator

    GENERATOR_STATS.reset()
    schema = SchemaGenerator(urlconf="tests.testapp.reference_urls").get_schema(request=None, public=True)

    assert sorted(schema["paths"]) == [
        "/references/",
        "/references/search/",
        "/references/typed/",
        "/references/{kind}/{target}/",
    ]
    assert not GENERATOR_STATS
