import enum

import pytest
from django.contrib.auth.models import AnonymousUser

from isik.django.apps.permissions.declarations import PermissionDeclaration
from isik.django.conf import override_isik
from isik.django.permissions import AllOf, AnyOf, all_of, any_of, permission_name, requirement_of, title
from tests.django.apps.permissions.declared import Permission


class Holding:
    """A signed-in user holding `names`, recording what it was asked."""

    is_authenticated = True

    def __init__(self, *names):
        self.names = set(names)
        self.asked = []

    def has_perm(self, name):
        self.asked.append(name)
        return name in self.names


class Choice(enum.Enum):
    SEE = "widgets:see:widget"


class TextChoice(enum.StrEnum):
    EDIT = "widgets:edit:widget"


class TestBuilding:
    def test_all_of_holds_its_members_in_order(self):
        assert all_of("a", "b") == AllOf(("a", "b"))

    def test_any_of_holds_its_members_in_order(self):
        assert any_of("a", "b") == AnyOf(("a", "b"))

    def test_they_nest(self):
        assert any_of("a", all_of("b", "c")).members == ("a", AllOf(("b", "c")))

    def test_a_member_of_the_same_kind_gives_its_members(self):
        assert all_of(all_of("a", "b"), "c") == AllOf(("a", "b", "c"))
        assert any_of("a", any_of("b", "c")) == AnyOf(("a", "b", "c"))

    def test_a_member_said_twice_is_said_once(self):
        assert any_of("a", any_of("a", "b"), "b") == AnyOf(("a", "b"))
        assert all_of("a", "a") == AllOf(("a",))
        assert all_of(any_of("a", "b"), any_of("a", "b")) == AnyOf(("a", "b"))

    def test_a_group_of_one_is_its_member(self):
        assert any_of("a", all_of("b")) == AnyOf(("a", "b"))
        assert all_of(any_of(all_of("a"))) == AllOf(("a",))

    def test_one_group_left_is_the_requirement(self):
        assert all_of(any_of("a", "b")) == AnyOf(("a", "b"))
        assert any_of(all_of(all_of("a", "b"))) == AllOf(("a", "b"))

    def test_a_group_of_one_name_stays_a_group(self):
        assert all_of("a") == AllOf(("a",))
        assert any_of("a") == AnyOf(("a",))

    def test_an_enum_member_is_its_value(self):
        assert all_of(Choice.SEE).members == ("widgets:see:widget",)

    def test_a_str_enum_member_is_kept_as_it_is(self):
        assert all_of(TextChoice.EDIT).members[0] is TextChoice.EDIT

    def test_a_declaration_is_kept_as_it_is(self):
        assert all_of(Permission.WIDGETS_SEE_WIDGET).members[0] is Permission.WIDGETS_SEE_WIDGET

    @pytest.mark.parametrize("build, caller", [(all_of, "all_of"), (any_of, "any_of")])
    def test_none_is_refused(self, build, caller):
        with pytest.raises(ValueError, match=rf"^{caller}\(\) needs at least one permission$"):
            build()

    def test_a_member_that_is_no_name_is_refused(self):
        with pytest.raises(TypeError, match=r"^A permission is a name, or an Enum member whose value is one - not 3$"):
            all_of(3)

    def test_an_enum_member_whose_value_is_no_name_is_refused(self):
        class Number(enum.Enum):
            ONE = 1

        with pytest.raises(TypeError, match=r"not 1$"):
            any_of(Number.ONE)

    def test_an_empty_name_is_refused(self):
        with pytest.raises(ValueError, match=r"^A permission needs a name, not an empty string$"):
            all_of("")

    def test_permission_name_answers_the_string(self):
        assert permission_name(Choice.SEE) == "widgets:see:widget"
        assert permission_name("x") == "x"


class TestRequirementOf:
    def test_a_requirement_is_itself(self):
        either = any_of("a", "b")
        assert requirement_of(either) is either

    def test_a_list_is_all_of_it(self):
        assert requirement_of(["a", "b"]) == all_of("a", "b")

    def test_a_tuple_is_all_of_it(self):
        assert requirement_of(("a", any_of("b", "c"))) == all_of("a", any_of("b", "c"))

    def test_a_name_is_all_of_it_alone(self):
        assert requirement_of("a") == all_of("a")


class TestReading:
    def test_all_of_reads_joined_by_and(self):
        assert str(all_of("a", "b")) == "a & b"

    def test_any_of_reads_joined_by_or(self):
        assert str(any_of("a", "b")) == "a | b"

    def test_a_nested_one_reads_in_parentheses(self):
        assert str(any_of(all_of("a", "b"), "c")) == "(a & b) | c"


class TestHeldBy:
    def test_all_of_needs_every_member(self):
        assert all_of("a", "b").held_by(Holding("a", "b")) is True
        assert all_of("a", "b").held_by(Holding("a")) is False

    def test_any_of_needs_one(self):
        assert any_of("a", "b").held_by(Holding("b")) is True
        assert any_of("a", "b").held_by(Holding()) is False

    def test_nested(self):
        either = any_of("a", all_of("b", "c"))
        assert either.held_by(Holding("b", "c")) is True
        assert either.held_by(Holding("b")) is False

    def test_a_caller_not_signed_in_holds_nothing_and_isnt_asked(self):
        class Anonymous:
            is_authenticated = False

            def has_perm(self, name):
                raise AssertionError("not to be asked")

        assert all_of("a").held_by(Anonymous()) is False
        assert any_of("a").missing(Anonymous()) == any_of("a")

    def test_an_anonymous_user_holds_nothing(self):
        assert all_of("a").held_by(AnonymousUser()) is False


class TestMissing:
    def test_none_where_held(self):
        assert all_of("a").missing(Holding("a")) is None
        assert any_of("a", "b").missing(Holding("b")) is None

    def test_all_of_names_only_those_lacked(self):
        assert all_of("a", "b", "c").missing(Holding("b")) == all_of("a", "c")

    def test_any_of_names_every_member(self):
        assert any_of("a", "b").missing(Holding()) == any_of("a", "b")

    def test_a_nested_all_of_inside_any_of_names_what_it_lacks(self):
        either = any_of("a", all_of("b", "c"))
        assert either.missing(Holding("b")) == AnyOf(("a", "c"))
        assert either.missing(Holding()) == AnyOf(("a", AllOf(("b", "c"))))

    def test_a_nested_any_of_inside_all_of_is_left_out_where_held(self):
        both = all_of("a", any_of("b", "c"))
        assert both.missing(Holding("c")) == all_of("a")
        assert both.missing(Holding("a")) == AnyOf(("b", "c"))

    def test_the_shape_stays_all_of_or_any_of(self):
        assert type(all_of("a").missing(Holding())) is AllOf
        assert type(any_of("a").missing(Holding())) is AnyOf


class TestAsData:
    def test_names_and_titles(self):
        assert any_of("a", all_of("b", "c")).as_data() == {
            "any_of": [
                {"name": "a", "title": "a"},
                {"all_of": [{"name": "b", "title": "b"}, {"name": "c", "title": "c"}]},
            ]
        }

    def test_a_declarations_title_is_its_label(self):
        assert all_of(Permission.WIDGETS_SEE_WIDGET).as_data() == {
            "all_of": [{"name": "widgets:see:widget", "title": "See widgets"}]
        }

    def test_a_name_is_a_str(self):
        assert type(all_of(TextChoice.EDIT).as_data()["all_of"][0]["name"]) is str


class TestTitle:
    def test_a_declarations_label(self):
        assert title(Permission.WIDGETS_EDIT_WIDGET) == "Edit widgets"

    def test_a_lazy_label_is_a_str(self):
        from isik._internal.translation import gettext_lazy

        declared = PermissionDeclaration("a:b:c", label=gettext_lazy("Lazy"))
        assert type(title(declared)) is str
        assert title(declared) == "Lazy"

    def test_a_plain_name_declared_in_the_apps_declarations(self):
        with override_isik(
            DJANGO={"PERMISSIONS": {"DECLARATIONS": "tests.django.apps.permissions.declared.Permission"}}
        ):
            assert title("site:manage:settings") == "Change the site's settings"

    def test_a_plain_name_declared_nowhere_is_itself(self):
        with override_isik(
            DJANGO={"PERMISSIONS": {"DECLARATIONS": "tests.django.apps.permissions.declared.Permission"}}
        ):
            assert title("nobody:declared:this") == "nobody:declared:this"

    def test_a_plain_name_with_no_declarations_is_itself(self):
        with override_isik(DJANGO={"PERMISSIONS": {}}):
            assert title("site:manage:settings") == "site:manage:settings"
