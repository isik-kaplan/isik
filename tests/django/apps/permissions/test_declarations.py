import pytest
from django.core.exceptions import ImproperlyConfigured

from isik.django.apps.permissions.declarations import (
    PermissionDeclaration,
    PermissionDeclarations,
    PermissionVocabulary,
)


def declared(name, **kwargs):
    return PermissionDeclaration(name, label=kwargs.pop("label", name), **kwargs)


class TestADeclaration:
    def test_is_its_name(self):
        made = declared("users:manage:user")

        assert made == "users:manage:user"
        assert isinstance(made, str)
        assert repr(made) == "<PermissionDeclaration 'users:manage:user'>"

    def test_says_nothing_beyond_its_label_unless_told(self):
        made = PermissionDeclaration("users:manage:user", label="Manage")

        assert (made.label, made.delegatable, made.unattended, made.requires, made.realms) == (
            "Manage",
            False,
            False,
            (),
            None,
        )

    def test_keeps_what_its_told(self):
        made = PermissionDeclaration(
            "users:manage:user",
            label="Manage",
            delegatable=True,
            unattended=True,
            requires=["users:see:user"],
            realms=["tenant", "tenant"],
        )

        assert (made.delegatable, made.unattended, made.requires, made.realms) == (
            True,
            True,
            ("users:see:user",),
            frozenset({"tenant"}),
        )

    def test_a_projects_own_takes_its_own_axes(self):
        class Standing(PermissionDeclaration):
            def __new__(cls, name, *, needs=(), **kwargs):
                self = super().__new__(cls, name, **kwargs)
                self.needs = needs
                return self

        made = Standing("users:manage:user", label="Manage", needs=("is_staff",))
        vocabulary = PermissionVocabulary([made])

        assert vocabulary.by_name["users:manage:user"].needs == ("is_staff",)
        assert vocabulary.for_realm("any") == (made,)


class TestDeclarations:
    def test_are_its_declarations_in_order_with_its_bases(self):
        class Base(PermissionDeclarations):
            B = declared("b:b:b")
            A = declared("a:a:a")
            NOT_ONE = "c:c:c"

        class Own(Base):
            D = declared("d:d:d")

        assert Own.declared() == ("b:b:b", "a:a:a", "d:d:d")
        assert [type(each) for each in Own.declared()] == [PermissionDeclaration] * 3

    def test_one_redeclared_keeps_the_subclass(self):
        class Base(PermissionDeclarations):
            A = declared("a:a:a", label="old")

        class Own(Base):
            A = declared("a:a:a", label="new")

        assert [each.label for each in Own.declared()] == ["new"]


class TestAVocabulary:
    def test_is_its_declarations_by_name(self):
        one, two = declared("a:a:a"), declared("b:b:b")

        vocabulary = PermissionVocabulary([one, two])

        assert vocabulary.by_name == {"a:a:a": one, "b:b:b": two}
        assert vocabulary.by_name["a:a:a"] is one

    def test_refuses_two_of_one_name(self):
        with pytest.raises(ImproperlyConfigured, match=r"^Two permissions are called a:a:a\.$"):
            PermissionVocabulary([declared("a:a:a"), declared("a:a:a")])

    @pytest.mark.parametrize("name", ["a:a", "a:a:a:a", ":a:a", "a::a", "a:a:", "aaa"])
    def test_refuses_a_name_that_isnt_where_action_what(self, name):
        with pytest.raises(ImproperlyConfigured, match=rf"^{name!r} isn't where:action:what\.$"):
            PermissionVocabulary([declared(name)])

    def test_takes_a_name_as_long_as_the_column(self):
        name = "a:a:" + "a" * 96

        assert list(PermissionVocabulary([declared(name)]).by_name) == [name]

    def test_refuses_a_longer_one(self):
        name = "a:a:" + "a" * 97

        with pytest.raises(
            ImproperlyConfigured, match=r"^a:a:a+ is longer than the 100 characters a permission's name may have\.$"
        ):
            PermissionVocabulary([declared(name)])

    def test_refuses_requiring_one_not_declared(self):
        with pytest.raises(ImproperlyConfigured, match=r"^a:a:a requires b:b:b, which isn't declared\.$"):
            PermissionVocabulary([declared("a:a:a", requires=["b:b:b"])])

    @pytest.mark.parametrize(
        ("requiring", "required"),
        [(None, None), (["one"], None), (["one"], ["one"]), (["one"], ["one", "two"])],
        ids=["both-everywhere", "required-everywhere", "same", "within"],
    )
    def test_takes_requiring_one_in_every_realm_it_is(self, requiring, required):
        PermissionVocabulary(
            [declared("a:a:a", requires=["b:b:b"], realms=requiring), declared("b:b:b", realms=required)]
        )

    @pytest.mark.parametrize(
        ("requiring", "required"),
        [(None, ["one"]), (["one", "two"], ["one"]), (["two"], ["one"])],
        ids=["requiring-everywhere", "wider", "elsewhere"],
    )
    def test_refuses_requiring_one_missing_from_a_realm_it_is(self, requiring, required):
        with pytest.raises(
            ImproperlyConfigured, match=r"^a:a:a requires b:b:b, which isn't declared in every realm a:a:a is\.$"
        ):
            PermissionVocabulary(
                [declared("a:a:a", requires=["b:b:b"], realms=requiring), declared("b:b:b", realms=required)]
            )

    def test_a_name_is_about_its_where(self):
        assert PermissionVocabulary([]).module_of("users:manage:user") == "users"

    def test_a_realms_declarations_include_those_everywhere(self):
        everywhere, one, other = declared("a:a:a"), declared("b:b:b", realms=["one"]), declared("c:c:c", realms=["x"])

        assert PermissionVocabulary([everywhere, one, other]).for_realm("one") == (everywhere, one)

    def test_the_delegatable_ones_sorted(self):
        vocabulary = PermissionVocabulary(
            [declared("b:b:b", delegatable=True), declared("c:c:c"), declared("a:a:a", delegatable=True)]
        )

        assert vocabulary.delegatable() == ["a:a:a", "b:b:b"]

    def test_those_not_delegatable_sorted_an_undeclared_one_too(self):
        vocabulary = PermissionVocabulary([declared("a:a:a", delegatable=True), declared("b:b:b")])

        assert vocabulary.not_delegatable(["z:z:z", "a:a:a", "b:b:b"]) == ["b:b:b", "z:z:z"]

    def test_a_closure_brings_what_each_requires_on_and_on(self):
        vocabulary = PermissionVocabulary(
            [declared("a:a:a", requires=["b:b:b"]), declared("b:b:b", requires=["c:c:c"]), declared("c:c:c")]
        )

        assert vocabulary.closure(["a:a:a", "x:x:x"]) == {"a:a:a", "b:b:b", "c:c:c", "x:x:x"}
        assert vocabulary.closure([]) == set()

    def test_a_closure_through_a_cycle_ends(self):
        vocabulary = PermissionVocabulary(
            [declared("a:a:a", requires=["b:b:b"]), declared("b:b:b", requires=["a:a:a"])]
        )

        assert vocabulary.closure(["a:a:a"]) == {"a:a:a", "b:b:b"}

    def test_a_closure_goes_on_past_a_name_given_twice(self):
        vocabulary = PermissionVocabulary([declared("a:a:a"), declared("b:b:b")])

        assert vocabulary.closure(["b:b:b", "a:a:a", "a:a:a"]) == {"a:a:a", "b:b:b"}

    def test_a_closure_is_of_plain_names(self):
        one = declared("a:a:a")

        (closed,) = PermissionVocabulary([one]).closure([one])

        assert type(closed) is str


def test_a_project_s_own_name_format():
    class Dotted(PermissionVocabulary):
        def validate_name(self, name):
            if "." not in name:
                raise ImproperlyConfigured("dotted")

        def module_of(self, name):
            return name.split(".")[0]

    vocabulary = Dotted([declared("users.manage")])

    assert vocabulary.module_of("users.manage") == "users"
    with pytest.raises(ImproperlyConfigured, match="^dotted$"):
        Dotted([declared("users:manage:user")])
