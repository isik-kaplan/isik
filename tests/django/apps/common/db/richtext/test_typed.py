"""Typed references - a pattern a writer types whole, held to what Python and JavaScript read alike and match fast, the
row it names looked up for the writer, and the filters a writer's control is drawn from."""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django_filters import rest_framework as filters
from rest_framework.test import APIClient

from isik.django.apps.common.db.richtext import references as referencing
from isik.django.apps.common.db.richtext import typed as typing
from isik.django.apps.common.db.richtext.references import Referenced, Show
from isik.django.apps.common.db.richtext.references_drf import ReferenceViewSet
from isik.django.apps.common.db.richtext.typed import Typed, javascript_of, typed_of
from tests.testapp.models import Memo, Widget
from tests.testapp.references import PersonViewSet, WidgetReference


FIELD = Memo._meta.get_field("body")
PERSON = referencing.references["person"]
WIDGET = referencing.references["widget"]


@pytest.fixture
def alice(db):
    return get_user_model().objects.create(username="alice", email="alice@example.com")


@pytest.fixture
def bob(db):
    return get_user_model().objects.create(username="bob", email="bob@example.com")


@pytest.fixture
def gadget(alice):
    return Widget.objects.create(name="Gadget", count=3, owner=alice)


def found(texts, user, **kwargs):
    return {
        text: (kind, row.pk) for text, (kind, row) in referencing.typed_matches(FIELD, texts, user, **kwargs).items()
    }


class TestThePattern:
    @pytest.mark.parametrize(
        ("pattern", "javascript"),
        [
            (r"ORD-([0-9]+)", r"ORD-([0-9]{1,})"),
            (r"ORD(?:ER)?-[0-9]{1,3}", r"ORD(?:ER){0,1}-[0-9]{1,3}"),
            (r"(?:ORD|ORDER)-[0-9]+", r"ORD(?:|ER)-[0-9]{1,}"),
            (r"[A-Z]{2,4}-[0-9]+", r"[A-Z]{2,4}-[0-9]{1,}"),
            (r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}"),
            (r"(?:ab|ac)", r"a[bc]"),
            (r"a|b|cd", r"(?:a|b|cd)"),
            (r"#[^ ]+", r"#[^\u{20}]{1,}"),
            (r"x[^\]\-a]y", r"x[^\]\-a]y"),
            (r"x[^a]y", r"x[^a]y"),
            (r"\$\{[a-z]+\}", r"\$\{[a-z]{1,}\}"),
            (r"a{2}?b", r"a{2}?b"),
            (r"a{1,3}?b", r"a{1,3}?b"),
            (r"(?:ab){2}c", r"(?:ab){2}c"),
            (r"(a)b", r"(a)b"),
            (r"(a){2}", r"(a){2}"),
            (r"[^a]{2}", r"[^a]{2}"),
            (r"(?:a|bc){2}x", r"(?:a|bc){2}x"),
            (r"x(?:bab?){1}c", r"x(?:bab{0,1}){1}c"),
            (r"[0-9]+", r"[0-9]{1,}"),
            (r"a+?b", r"a{1,}?b"),
            (r"[^ab]+a", r"[^ab]{1,}a"),
            (r"x(?:a?b){2}c", r"x(?:a{0,1}b){2}c"),
            (r"[^-]x", r"[^\-]x"),
            (r"[!-\-]x", r"[!-\-]x"),
            (r"[\--/]x", r"[\--\/]x"),
            (r"é–~", r"\u{e9}\u{2013}~"),
            (r"!/", r"!\/"),
            ("a\tb", r"a\u{9}b"),
            ("[\x7f-\x80]", r"[\u{7f}-\u{80}]"),
        ],
    )
    def test_written_for_javascript(self, pattern, javascript):
        assert javascript_of(pattern) == javascript
        assert Typed(pattern, field="count").javascript == javascript

    @pytest.mark.parametrize(
        ("pattern", "why"),
        [
            (r"(?:[0-9]{1,12}){1,12}x", "[0-9]{1,12} starts like what follows it, so it can't tell where it stops"),
            (r"[0-9]{1,50}[0-9]{1,50}", "[0-9]{1,50} starts like what follows it, so it can't tell where it stops"),
            (r"(a+)+", "a{1,} starts like what follows it, so it can't tell where it stops"),
            (r"x(?:a|b)?b", "[ab]{0,1} starts like what follows it, so it can't tell where it stops"),
            (r"x(?:ab)?a", "(?:ab){0,1} starts like what follows it, so it can't tell where it stops"),
            (r"x[^b]*b?c", "[^b]{0,} starts like what follows it, so it can't tell where it stops"),
            (r"(?:a(?:b|))+b", "two alternatives of (?:b|) start alike"),
            (r"(?:a|bc|bd|e)", "two alternatives of (?:a|bc|bd|e) start alike"),
            (r"x(?:a|)a", "two alternatives of (?:a|) start alike"),
            (r"(?:a?){2}b", "a{0,1} starts like what follows it, so it can't tell where it stops"),
            (r"[^ab]+c", "[^ab]{1,} starts like what follows it, so it can't tell where it stops"),
            (r"x[a-c]?b?d", "[a-c]{0,1} starts like what follows it, so it can't tell where it stops"),
            (r"xb?b?", "b{0,1} starts like what follows it, so it can't tell where it stops"),
            (r"x(?:b?|bc)d", "two alternatives of (?:b{0,1}|bc) start alike"),
            (r"x(?:a|b|ac)", "two alternatives of (?:a|b|ac) start alike"),
            (r"[0-9]+?[0-9]", "[0-9]{1,}? starts like what follows it, so it can't tell where it stops"),
            (r"x(?:){2}?", "(?:){2}? repeats what can match empty text"),
            (r"(?:bab?){2}", "b{0,1} starts like what follows it, so it can't tell where it stops"),
            (r"x(?:){2}", "(?:){2} repeats what can match empty text"),
            (r"a*", "it can match empty text"),
            (r"(?:a|)", "it can match empty text"),
            (r"\d", "it uses a class escape such as \\d"),
            (r"[\w-]", "it uses a class escape such as \\d"),
            (r"a.", "it uses a dot (.)"),
            (r"^a", "it uses an anchor"),
            (r"a(?=b)", "it uses a lookaround"),
            (r"a(?!b)", "it uses a lookaround"),
            (r"(?<=a)b", "it uses a lookaround"),
            (r"(a)\1", "it uses a backreference"),
            (r"(a)(?(1)b|c)", "it uses a conditional group"),
            (r"a++", "it uses a possessive repeat"),
            (r"(?>a)", "it uses an atomic group"),
            (r"(?P<x>a)", "it names a group"),
            (r"(?i)a", "it sets flags"),
            (r"x(?i:a)", "it sets flags"),
            (r"x(?-i:a)", "it sets flags"),
        ],
    )
    def test_refused(self, pattern, why):
        with pytest.raises(ImproperlyConfigured) as refused:
            javascript_of(pattern)

        assert str(refused.value) == f"{pattern!r} can't be typed - {why}; see Typed."

    def test_a_repeat_whose_body_is_checked_first(self):
        with pytest.raises(ImproperlyConfigured) as refused:
            javascript_of(r"(?:\b)+")

        assert str(refused.value) == "'(?:\\\\b)+' can't be typed - it uses an anchor; see Typed."

    def test_no_pattern(self):
        with pytest.raises(ImproperlyConfigured) as refused:
            javascript_of("(")
        with pytest.raises(ImproperlyConfigured) as not_text:
            javascript_of(3)

        assert str(refused.value) == "'(' is no pattern: missing ), unterminated subpattern at position 0"
        assert isinstance(refused.value.__cause__, Exception)
        assert str(not_text.value) == "A typed pattern is a string - not 3."

    def test_a_flag_on_a_compiled_pattern_s_own_is_none(self):
        # A pattern of bytes is no text.
        with pytest.raises(ImproperlyConfigured):
            javascript_of(b"a")

    def test_character_sets(self):
        assert typing._union([(5, 6)], [(1, 2), (3, 3)], [(8, 9)]) == [(1, 3), (5, 6), (8, 9)]
        assert typing._union([(1, 5)], [(2, 3)]) == [(1, 5)]
        assert typing._union([(1, 2)], [(4, 5)]) == [(1, 2), (4, 5)]
        assert typing._complement([(0, 4), (6, 6)]) == [(5, 5), (7, typing.LAST)]
        assert typing._complement([(1, typing.LAST)]) == [(0, 0)]
        assert typing._complement([]) == [(0, typing.LAST)]
        assert typing._complement([(0, typing.LAST - 1)]) == [(typing.LAST, typing.LAST)]
        assert typing._overlap([(1, 2)], [(2, 3)])
        assert typing._overlap([(2, 3)], [(1, 2)])
        assert not typing._overlap([(1, 2)], [(3, 4)])
        assert not typing._overlap([(3, 4)], [(1, 2)])

    def test_a_class_merges_its_ranges(self):
        assert typing._characters(typing.sre.IN, [(typing.sre.RANGE, (97, 99)), (typing.sre.LITERAL, 100)]) == [
            (97, 100)
        ]
        assert typing._characters(typing.sre.NOT_LITERAL, 97) == [(0, 96), (98, typing.LAST)]


class TestTyped:
    def test_finds_by_one_of_find_and_field(self):
        message = "A Typed finds its rows by find= or by field= - exactly one of them."
        with pytest.raises(ImproperlyConfigured) as neither:
            Typed("a")
        with pytest.raises(ImproperlyConfigured) as both:
            Typed("a", find=lambda rows, texts: [], field="name")

        assert str(neither.value) == str(both.value) == message

    def test_its_parts(self):
        def find(rows, texts):
            return []

        typed = Typed("a", find=find)

        assert (typed.pattern, typed.find, typed.field, typed.compiled.pattern) == ("a", find, None, "a")
        assert repr(typed) == "Typed('a')"

    def test_typed_of(self):
        one, other = Typed("a", field="name"), Typed("b", field="name")

        assert typed_of(None) == []
        assert typed_of(one) == [one]
        assert typed_of([one, other]) == [one, other]
        assert typed_of((one,)) == [one]


class TestFindingWhatIsTyped:
    def test_by_a_field(self, alice, gadget):
        assert found(["W-3", "W-03", "W-4", "W-", "w-3", "W-3 "], alice) == {
            "W-3": ("widget", gadget.pk),
            "W-03": ("widget", gadget.pk),
        }

    def test_the_whole_match_without_a_group(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(WidgetReference, "typed", Typed(r"[A-Z][a-z]+", field="name"))

        assert found(["Gadget", "Gizmo", "gadget"], alice) == {"Gadget": ("widget", gadget.pk)}

    def test_a_value_the_column_can_t_hold(self, alice, gadget):
        assert found(["W-99999999999999999999", "W-3"], alice) == {"W-3": ("widget", gadget.pk)}

    def test_a_group_that_took_no_part(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(WidgetReference, "typed", Typed(r"W(?:-([0-9]+)|x)", field="count"))

        assert found(["Wx", "W-3"], alice) == {"W-3": ("widget", gadget.pk)}

    def test_nothing_the_column_takes(self, alice, gadget, django_assert_num_queries):
        with django_assert_num_queries(0):
            assert found(["W-99999999999999999999"], alice) == {}

    def test_a_text_with_a_null_character(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(WidgetReference, "typed", Typed(r"[^ ]+", field="name"))

        assert found(["Gad\x00get", "Gadget"], alice) == {"Gadget": ("widget", gadget.pk)}

    def test_by_find(self, alice, bob):
        assert found(["~bob", "~alice", "~carol", "~"], alice) == {
            "~bob": ("person", bob.pk),
            "~alice": ("person", alice.pk),
        }

    def test_find_is_given_the_rows_the_writer_may_find_and_the_texts(self, monkeypatch, alice, bob):
        seen = []

        def find(rows, texts):
            seen.append((sorted(rows.values_list("username", flat=True)), texts))
            return [(texts[0], bob)]

        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("person", typed=Typed(r"~[a-z]+", find=find))])
        monkeypatch.setattr(PersonViewSet, "queryset", get_user_model().objects.exclude(username="alice"))

        assert found(["~x", "W-1", "~y"], alice) == {"~x": ("person", bob.pk)}
        assert seen == [(["bob"], ["~x", "~y"])]

    def test_a_row_the_writer_can_t_find(self, bob, gadget):
        assert found(["W-3"], bob) == {}

    def test_several_rows(self, alice, gadget):
        Widget.objects.create(name="Other", count=3, owner=alice)

        assert found(["W-3"], alice) == {}

    def test_two_kinds_naming_one_text(self, monkeypatch, alice, gadget):
        claims = Typed(r"W-[0-9]+", find=lambda rows, texts: [(text, rows.get(username="alice")) for text in texts])
        monkeypatch.setattr(FIELD, "reference_kinds", ["widget", Referenced("person", typed=claims)])

        assert found(["W-3", "W-4"], alice) == {"W-4": ("person", alice.pk)}

    def test_a_second_pattern_of_a_kind(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(
            WidgetReference, "typed", [Typed(r"Z-([0-9]+)", field="count"), Typed(r"W-([0-9]+)", field="count")]
        )

        assert found(["W-3"], alice) == {"W-3": ("widget", gadget.pk)}

    def test_through_the_field_s_narrowing(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("widget", narrow=lambda rows, user: rows.none())])

        assert found(["W-3"], alice) == {}

    def test_one_row_named_twice_is_one(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(
            WidgetReference, "typed", [Typed(r"W-([0-9]+)", field="count"), Typed(r"W-([0-9])", field="count")]
        )

        assert found(["W-3"], alice) == {"W-3": ("widget", gadget.pk)}

    def test_a_field_s_own_and_none(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("widget", typed=[])])

        assert found(["W-3"], alice) == {}

    def test_a_kind_typed_by_nothing(self, monkeypatch, alice, gadget):
        monkeypatch.setattr(WidgetReference, "typed", None)

        assert found(["W-3"], alice) == {}

    def test_one_query_a_pattern(self, alice, bob, gadget, django_assert_num_queries):
        texts = ["W-3", "W-4", "~bob", "~alice", "nothing"]

        with django_assert_num_queries(2):
            assert len(found(texts, alice)) == 3

    def test_answered_in_the_order_given(self, alice, bob, gadget):
        assert list(found(["~bob", "W-3", "~alice"], alice)) == ["~bob", "W-3", "~alice"]

    def test_as_the_asking_request(self, rf, monkeypatch, alice, bob):
        seen = []
        real = referencing._viewset_rows

        def rows(reference, user, **kwargs):
            seen.append((kwargs["auth"], kwargs["base"]))
            return real(reference, user, **kwargs)

        monkeypatch.setattr(referencing, "_viewset_rows", rows)
        base = rf.get("/v0/references/")

        assert found(["~bob"], alice, auth="key", base=base) == {"~bob": ("person", bob.pk)}
        assert seen == [("key", base)]


class TestChecks:
    def test_the_test_project_has_none(self):
        assert referencing.typed_problems("x", Widget, WIDGET.typed) == []

    def test_what_isn_t_a_typed_and_a_field_the_model_lacks(self, monkeypatch):
        monkeypatch.setattr(
            WidgetReference,
            "typed",
            [r"W-[0-9]+", Typed(r"X-[0-9]+", find=lambda rows, texts: []), Typed(r"W-[0-9]+", field="nothing")],
        )

        assert referencing.declaration_problems() == [
            "The reference widget types 'W-[0-9]+' - a Typed, or a list of them.",
            "The reference widget looks 'W-[0-9]+' up in nothing, which testapp.Widget has no field for.",
        ]

    def test_a_field_s_own(self, monkeypatch):
        monkeypatch.setattr(
            FIELD, "reference_kinds", [Referenced("widget", typed=Typed(r"W-[0-9]+", field="nothing")), "person"]
        )

        assert referencing.field_problems("f", FIELD) == [
            "f (widget) looks 'W-[0-9]+' up in nothing, which testapp.Widget has no field for."
        ]

    def test_a_field_s_own_for_a_kind_of_no_model(self, monkeypatch):
        monkeypatch.setattr(WidgetReference, "model", None)
        monkeypatch.setattr(FIELD, "reference_kinds", [Referenced("widget", typed=Typed(r"W", field="nothing"))])

        assert referencing.field_problems("f", FIELD) == []


class TestTheEndpoint:
    @pytest.fixture(autouse=True)
    def routed(self, settings, monkeypatch):
        settings.ROOT_URLCONF = "tests.testapp.reference_urls"
        monkeypatch.setattr(ReferenceViewSet, "typed_limit", 3)

    def post(self, user, data, field="testapp.Memo.body"):
        client = APIClient()
        client.force_authenticate(user)
        return client.post(f"/references/typed/?field={field}", data, format="json")

    def test_its_matches(self, alice, bob, gadget):
        answer = self.post(alice, {"texts": ["~bob", "W-3", "W-9"]})

        assert answer.status_code == 200
        assert answer.json() == {
            "matches": [
                {
                    "text": "~bob",
                    "kind": "person",
                    "id": str(bob.pk),
                    "show": "name",
                    "shown": {"text": "bob", "href": None},
                },
                {
                    "text": "W-3",
                    "kind": "widget",
                    "id": str(gadget.pk),
                    "show": "link",
                    "shown": {"text": "Gadget", "href": f"/widgets/{gadget.pk}/"},
                },
            ]
        }

    def test_a_text_sent_twice_is_answered_once(self, alice, gadget):
        answer = self.post(alice, {"texts": ["W-3", "W-3", " W-3"]})

        assert [each["text"] for each in answer.json()["matches"]] == ["W-3"]

    def test_a_show_with_nothing_yet(self, monkeypatch, alice):
        empty = Widget.objects.create(name="Empty", count=7, owner=alice)
        monkeypatch.setattr(WidgetReference, "shows", {"none": Show(lambda widget: None, label="None")})

        answer = self.post(alice, {"texts": ["W-7"]})

        assert answer.json()["matches"] == [
            {
                "text": "W-7",
                "kind": "widget",
                "id": str(empty.pk),
                "show": "none",
                "shown": {"text": None, "href": None},
            }
        ]

    def test_at_most_its_limit(self, alice):
        answer = self.post(alice, {"texts": ["a", "a", "b", "c"]})

        assert answer.status_code == 400
        assert answer.json() == {"texts": ["At most 3 texts at once."]}
        assert self.post(alice, {"texts": ["a", "a", "b"]}).status_code == 200

    @pytest.mark.parametrize("data", [{}, {"texts": "W-3"}, {"texts": [3, None]}])
    def test_what_isn_t_texts(self, alice, data):
        assert self.post(alice, data).status_code == 400

    def test_an_empty_text(self, alice):
        assert self.post(alice, {"texts": [""]}).json() == {"matches": []}

    def test_a_field_taking_none(self, alice):
        answer = self.post(alice, {"texts": ["W-3"]}, field="testapp.Memo.nothing")

        assert answer.status_code == 400

    def test_its_limit_unset(self, monkeypatch, alice):
        monkeypatch.setattr(ReferenceViewSet, "typed_limit", None)

        with pytest.raises(ImproperlyConfigured) as unset:
            self.post(alice, {"texts": ["W-3"]})

        assert str(unset.value) == "ReferenceViewSet answers at most typed_limit texts at once - set it."

    def test_as_the_asking_request(self, monkeypatch, alice):
        asked = []
        monkeypatch.setattr(referencing, "typed_matches", lambda *args, **kwargs: asked.append(kwargs) or {})

        self.post(alice, {"texts": ["W-3"]})

        assert list(asked[0]) == ["auth", "base"]

    def test_its_checks_pass_routed(self):
        from isik.django.apps.common import checks

        assert checks.every_routed_write_honors_an_idempotency_key(app_configs=None) == []
        assert checks.every_routed_write_to_one_object_asks_if_match(app_configs=None) == []
        from isik.django.apps.common.db.richtext import references_drf

        own = references_drf._own_exemptions()

        assert {name: exemption.reason for name, exemption in own.items()} == {
            "typed": "reads which rows its texts name and writes nothing"
        }
        assert list(ReferenceViewSet.idempotency_exempt_actions) == ["typed"]

    def test_its_filter_type_is_named_in_the_schema(self):
        from drf_spectacular.drainage import GENERATOR_STATS
        from drf_spectacular.generators import SchemaGenerator
        from drf_spectacular.plumbing import _load_enum_name_overrides
        from drf_spectacular.settings import patched_settings

        from isik.django.drf.spectacular import enum_name_overrides

        _load_enum_name_overrides.cache_clear()
        GENERATOR_STATS.reset()
        try:
            with patched_settings({"ENUM_NAME_OVERRIDES": enum_name_overrides()}):
                schema = SchemaGenerator(urlconf="tests.testapp.reference_urls").get_schema(request=None, public=True)
        finally:
            _load_enum_name_overrides.cache_clear()

        assert schema["components"]["schemas"]["ReferenceFilterTypeEnum"]["enum"] == ["choice", "boolean", "text"]
        assert schema["components"]["schemas"]["ReferenceFilter"]["properties"]["type"] == {
            "$ref": "#/components/schemas/ReferenceFilterTypeEnum"
        }
        assert not GENERATOR_STATS

    def test_signed_in_only(self, db):
        answer = APIClient().post("/references/typed/?field=testapp.Memo.body", {"texts": []}, format="json")

        assert answer.status_code in (401, 403)


def colors():
    return [("red", "Red"), ("Dark", [("navy", "Navy"), ("", "None at all")])]


class PersonFilters(filters.FilterSet):
    color = filters.ChoiceFilter(field_name="username", choices=colors, null_label="No color")
    colors = filters.MultipleChoiceFilter(field_name="username", choices=[(1, "One")], label="Colors")
    sized = filters.TypedChoiceFilter(field_name="username", choices=[("s", "Small")], coerce=str)
    sizes = filters.TypedMultipleChoiceFilter(field_name="username", choices=[("s", "Small")])
    friend = filters.ModelChoiceFilter(field_name="groups", queryset=get_user_model().objects.all())
    friends = filters.ModelMultipleChoiceFilter(field_name="groups", queryset=get_user_model().objects.all())
    named = filters.AllValuesFilter(field_name="username")
    names = filters.AllValuesMultipleFilter(field_name="username")
    staff = filters.BooleanFilter(field_name="is_staff")
    joined = filters.DateFilter(field_name="date_joined", lookup_expr="gte")

    class Meta:
        model = get_user_model()
        fields = []


class TestFilterTerms:
    def test_each_kind_of_filter(self, monkeypatch, alice):
        monkeypatch.setattr(PersonViewSet, "filterset_fields", None)
        monkeypatch.setattr(PersonViewSet, "filterset_class", PersonFilters, raising=False)
        monkeypatch.setattr(PERSON, "filters", {})

        terms = referencing.writer_filters(PERSON, alice)

        def of(label, kind, multiple=False, choices=None):
            return {"label": label, "type": kind, "multiple": multiple, "choices": choices}

        assert terms == {
            "color": of(
                "Username",
                "choice",
                choices=[
                    {"value": "null", "label": "No color"},
                    {"value": "red", "label": "Red"},
                    {"value": "navy", "label": "Navy"},
                ],
            ),
            "colors": of("Colors", "choice", True, [{"value": "1", "label": "One"}]),
            "sized": of("Username", "choice", choices=[{"value": "s", "label": "Small"}]),
            "sizes": of("Username", "choice", True, [{"value": "s", "label": "Small"}]),
            "friend": of("Groups", "choice"),
            "friends": of("Groups", "choice", True),
            "named": of("Username", "choice"),
            "names": of("Username", "choice", True),
            "staff": of("Staff status", "boolean"),
            "joined": of("Date joined is greater than or equal to", "text"),
        }

    def test_choices_are_read_as_each_writer_asks(self, monkeypatch, alice):
        monkeypatch.setattr(PersonViewSet, "filterset_fields", None)
        monkeypatch.setattr(PersonViewSet, "filterset_class", PersonFilters, raising=False)
        monkeypatch.setattr(PERSON, "filters", {})
        given = [[("red", "Red")], [("blue", "Blue")]]
        color = PersonFilters.base_filters["color"]
        monkeypatch.setattr(color, "extra", {**color.extra, "choices": lambda: given.pop(0)})

        first = referencing.writer_filters(PERSON, alice)["color"]["choices"]
        second = referencing.writer_filters(PERSON, alice)["color"]["choices"]

        assert [each["value"] for each in first] == ["null", "red"]
        assert [each["value"] for each in second] == ["null", "blue"]

    def test_choices_a_filterset_makes_for_the_asking_writer(self, monkeypatch, alice):
        class Yours(filters.FilterSet):
            mine = filters.ChoiceFilter(field_name="username", choices=[])

            class Meta:
                model = get_user_model()
                fields = []

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                name = self.request.user.username
                self.filters["mine"].extra["choices"] = [(name, name)]

        monkeypatch.setattr(PersonViewSet, "filterset_fields", None)
        monkeypatch.setattr(PersonViewSet, "filterset_class", Yours, raising=False)
        monkeypatch.setattr(PERSON, "filters", {})

        assert referencing.writer_filters(PERSON, alice)["mine"]["choices"] == [{"value": "alice", "label": "alice"}]

    def test_through_the_endpoint(self, settings, monkeypatch, alice):
        settings.ROOT_URLCONF = "tests.testapp.reference_urls"
        monkeypatch.setattr(PersonViewSet, "filterset_fields", None)
        monkeypatch.setattr(PersonViewSet, "filterset_class", PersonFilters, raising=False)
        monkeypatch.setattr(PERSON, "filters", {})
        client = APIClient()
        client.force_authenticate(alice)

        kinds = client.get("/references/", {"field": "testapp.Memo.body"}).json()

        assert kinds[1]["filters"][1] == {
            "name": "colors",
            "label": "Colors",
            "type": "choice",
            "multiple": True,
            "choices": [{"value": "1", "label": "One"}],
        }
