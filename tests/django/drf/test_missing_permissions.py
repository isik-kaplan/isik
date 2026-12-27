from rest_framework.permissions import AND, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate

from isik.django.conf import override_isik
from isik.django.drf.permissions import IsSuperUser, django_permission, guarding, is_owner, required_by
from isik.django.drf.viewsets import BaseViewSet
from isik.django.drf.viewsets.missing_permissions import shows_missing
from isik.django.permissions import all_of, any_of
from tests.django.apps.permissions.declared import Permission


class Holding:
    is_authenticated = True
    is_active = True
    is_superuser = False
    pk = 1

    def __init__(self, *names):
        self.names = set(names)

    def has_perm(self, name):
        return name in self.names


def everyone(request, view):
    return True


def nobody(request, view):
    return False


SHOWN = {"DJANGO": {"DRF": {"SHOWS_MISSING_PERMISSIONS": everyone}}}


class Refuses(BasePermission):
    message = "Refused by its own rule."
    code = "own_rule"

    def has_permission(self, request, view):
        return False


class Row:
    owner = None


class SaysItsOwn(BasePermission):
    required = all_of("a:b:c", "d:e:f")

    def has_permission(self, request, view):
        return self.required.held_by(request.user)


class SaysItsOwnAsAProperty(BasePermission):
    @property
    def required(self):
        return any_of("a:b:c", "d:e:f")


def acting(action):
    return type("View", (), {"action": action})()


def view_with(*permissions, row=None):
    class Things(BaseViewSet):
        permission_classes = list(permissions)

        def list(self, request):
            return Response([])

        def retrieve(self, request, pk=None):
            self.check_object_permissions(request, row)
            return Response({})

    return Things


def ask(view, user, action="list"):
    request = APIRequestFactory().get("/")
    force_authenticate(request, user=user)
    if action == "list":
        return view.as_view({"get": "list"})(request)
    return view.as_view({"get": "retrieve"})(request, pk="1")


class TestRefused:
    @override_isik(**SHOWN)
    def test_names_the_one_permission_lacked(self):
        response = ask(view_with(django_permission(Permission.WIDGETS_SEE_WIDGET)), Holding())

        assert response.status_code == 403
        assert response.data == {
            "detail": "You need the widgets:see:widget permission to do this.",
            "missing": {"all_of": [{"name": "widgets:see:widget", "title": "See widgets"}]},
        }
        assert response.data["detail"].code == "permission_denied"

    @override_isik(**SHOWN)
    def test_or_is_any_of_and_and_all_of_kept_apart(self):
        permission = django_permission("a:b:c") | (django_permission("d:e:f") & django_permission("g:h:i"))

        response = ask(view_with(permission), Holding("d:e:f"))

        assert response.data["missing"] == {
            "any_of": [{"name": "a:b:c", "title": "a:b:c"}, {"name": "g:h:i", "title": "g:h:i"}]
        }

    @override_isik(**SHOWN)
    def test_both_sides_lacked_keep_their_groups(self):
        permission = django_permission("a:b:c") | (django_permission("d:e:f") & django_permission("g:h:i"))

        response = ask(view_with(permission), Holding())

        assert response.data["missing"] == {
            "any_of": [
                {"name": "a:b:c", "title": "a:b:c"},
                {"all_of": [{"name": "d:e:f", "title": "d:e:f"}, {"name": "g:h:i", "title": "g:h:i"}]},
            ]
        }

    @override_isik(**SHOWN)
    def test_a_requirement_given_whole(self):
        response = ask(view_with(django_permission(any_of("a:b:c", "d:e:f"))), Holding())

        assert response.data["detail"] == "You need these permissions to do this: a:b:c | d:e:f."
        assert response.data["missing"] == {
            "any_of": [{"name": "a:b:c", "title": "a:b:c"}, {"name": "d:e:f", "title": "d:e:f"}]
        }

    @override_isik(**SHOWN)
    def test_the_check_that_refused_is_the_one_read(self):
        response = ask(view_with(django_permission("a:b:c"), django_permission("d:e:f")), Holding("a:b:c"))

        assert response.data["missing"] == {"all_of": [{"name": "d:e:f", "title": "d:e:f"}]}

    @override_isik(**SHOWN)
    def test_a_check_requiring_no_permission_adds_nothing_and_keeps_its_code(self):
        response = ask(view_with(Refuses), Holding())

        assert response.data == {"detail": "Refused by its own rule."}
        assert response.data["detail"].code == "own_rule"

    @override_isik(**SHOWN)
    def test_refused_for_something_else_with_every_permission_held(self):
        response = ask(view_with(django_permission("a:b:c") & Refuses), Holding("a:b:c"))

        assert "missing" not in response.data

    @override_isik(**SHOWN)
    def test_at_the_object(self):
        class OnlyRow(BasePermission):
            def has_object_permission(self, request, view, obj):
                return False

        response = ask(view_with(OnlyRow | django_permission("a:b:c"), row=Row()), Holding(), action="retrieve")

        assert response.status_code == 403
        assert response.data["missing"] == {"all_of": [{"name": "a:b:c", "title": "a:b:c"}]}

    @override_isik(**SHOWN)
    def test_at_the_object_holding_what_it_needs_is_let_through(self):
        response = ask(
            view_with(django_permission("a:b:c") | is_owner("owner"), row=Row()), Holding("a:b:c"), action="retrieve"
        )
        assert response.status_code == 200

    @override_isik(**SHOWN)
    def test_at_the_object_refused_for_something_else(self):
        response = ask(view_with(is_owner("owner"), row=Row()), Holding(), action="retrieve")

        assert response.status_code == 403
        assert "missing" not in response.data

    def test_shown_to_nobody_unless_the_project_says(self):
        response = ask(view_with(django_permission("a:b:c")), Holding())

        assert response.status_code == 403
        assert "missing" not in response.data

    @override_isik(DJANGO={"DRF": {"SHOWS_MISSING_PERMISSIONS": nobody}})
    def test_shown_to_nobody_the_hook_refuses(self):
        response = ask(view_with(django_permission("a:b:c")), Holding())

        assert "missing" not in response.data

    @override_isik(DJANGO={"DRF": {"SHOWS_MISSING_PERMISSIONS": "tests.django.drf.test_missing_permissions.everyone"}})
    def test_the_hook_by_its_dotted_path(self):
        response = ask(view_with(django_permission("a:b:c")), Holding())

        assert response.data["missing"] == {"all_of": [{"name": "a:b:c", "title": "a:b:c"}]}

    @override_isik(**SHOWN)
    def test_a_refusal_not_signed_in_is_no_permission_refusal(self):
        request = APIRequestFactory().get("/")
        response = view_with(IsAuthenticated, django_permission("a:b:c")).as_view({"get": "list"})(request)

        assert response.status_code in (401, 403)
        assert "missing" not in response.data

    @override_isik(**SHOWN)
    def test_a_request_let_through_is_answered(self):
        assert ask(view_with(django_permission("a:b:c")), Holding("a:b:c")).status_code == 200


class TestRefusedByAGuard:
    def test_names_what_its_predicate_requires(self):
        view = view_with(guarding(django_permission("a:b:c"), actions=["list"]))
        with override_isik(**SHOWN):
            response = ask(view, Holding())
        assert response.data["missing"] == {"all_of": [{"name": "a:b:c", "title": "a:b:c"}]}

    def test_tells_its_predicates_code(self):
        view = view_with(guarding(Refuses, actions=["list"]))
        with override_isik(**SHOWN):
            response = ask(view, Holding())
        assert (str(response.data["detail"]), response.data["detail"].code) == ("Refused by its own rule.", "own_rule")
        assert "missing" not in response.data

    def test_a_permission_saying_its_own(self):
        with override_isik(**SHOWN):
            response = ask(view_with(SaysItsOwn), Holding("a:b:c"))
        assert response.data["missing"] == {"all_of": [{"name": "d:e:f", "title": "d:e:f"}]}


class TestShowsMissing:
    def test_asks_the_hook_with_the_request_and_view(self):
        asked = []

        def hook(request, view):
            asked.append((request, view))
            return 1

        with override_isik(DJANGO={"DRF": {"SHOWS_MISSING_PERMISSIONS": hook}}):
            assert shows_missing("request", "view") is True
        assert asked == [("request", "view")]


class TestRequiredBy:
    def test_a_django_permission(self):
        assert required_by(django_permission("a:b:c")()) == all_of("a:b:c")

    def test_and_is_all_of(self):
        assert required_by((django_permission("a:b:c") & django_permission("d:e:f"))()) == all_of("a:b:c", "d:e:f")

    def test_or_is_any_of(self):
        assert required_by((django_permission("a:b:c") | django_permission("d:e:f"))()) == any_of("a:b:c", "d:e:f")

    def test_a_side_requiring_none_is_left_out(self):
        assert required_by((django_permission("a:b:c") | IsSuperUser)()) == all_of("a:b:c")
        assert required_by((IsSuperUser & django_permission("a:b:c"))()) == all_of("a:b:c")

    def test_none_for_a_check_requiring_none(self):
        assert required_by(IsSuperUser()) is None
        assert required_by((IsSuperUser | IsAuthenticated)()) is None

    def test_not_requires_nothing(self):
        assert required_by((~django_permission("a:b:c"))()) is None

    def test_a_permission_saying_its_own(self):
        assert required_by(SaysItsOwn()) == all_of("a:b:c", "d:e:f")
        assert required_by(SaysItsOwnAsAProperty()) == any_of("a:b:c", "d:e:f")

    def test_an_action_guard_requires_its_predicates_on_its_actions(self):
        guard = guarding(django_permission("a:b:c") | SaysItsOwnAsAProperty, actions=["destroy"])()
        assert required_by(guard, acting("destroy")) == any_of("a:b:c", "d:e:f")

    def test_an_action_guard_requires_nothing_elsewhere(self):
        guard = guarding(django_permission("a:b:c"), actions=["destroy"])()
        assert required_by(guard, acting("list")) is None
        assert required_by(guard) is None

    def test_a_field_guard_requires_nothing(self):
        assert required_by(guarding(django_permission("a:b:c"), fields=["count"])(), acting("update")) is None

    def test_a_guard_inside_and_or_is_read_with_the_view(self):
        guard = guarding(django_permission("a:b:c"), actions=["destroy"])
        both = AND(guard(), django_permission("d:e:f")())
        assert required_by(both, acting("destroy")) == all_of("a:b:c", "d:e:f")
        assert required_by(both, acting("list")) == all_of("d:e:f")
        either = AND(django_permission("d:e:f")(), guard())
        assert required_by(either, acting("destroy")) == all_of("d:e:f", "a:b:c")

    def test_a_guard_inside_a_guard_is_read_with_the_view(self):
        inner = guarding(django_permission("a:b:c"), actions=["destroy"])
        outer = guarding(inner, actions=["destroy", "list"])()
        assert required_by(outer, acting("destroy")) == all_of("a:b:c")
        assert required_by(outer, acting("list")) is None


class TestDjangoPermissionOfARequirement:
    def test_holds_it_as_required(self):
        either = any_of("a:b:c", "d:e:f")
        assert django_permission(either).required is either

    def test_a_name_is_required_alone(self):
        assert django_permission("a:b:c").required == all_of("a:b:c")

    def test_its_class_name_reads_the_requirement(self):
        assert django_permission(all_of("a:b:c", any_of("d:e:f", "g:h:i"))).__name__ == "HasABCAndDEFOrGHI"


class Gadgets(BaseViewSet):
    endpoint = "things"
    permission_classes = [
        IsAuthenticated,
        django_permission("a:b:c") | django_permission("d:e:f"),
        django_permission("g:h:i"),
    ]

    def list(self, request):
        return Response([])


class Open(BaseViewSet):
    endpoint = "things"
    permission_classes = [IsAuthenticated]

    def list(self, request):
        return Response([])


class OnePermission(BaseViewSet):
    endpoint = "things"
    permission_classes = [django_permission(Permission.WIDGETS_SEE_WIDGET)]

    def list(self, request):
        return Response([])


class GuardedGadgets(BaseViewSet):
    endpoint = "things"
    permission_classes = [IsAuthenticated, guarding(django_permission("a:b:c"), actions=["retrieve"])]

    def list(self, request):
        return Response([])

    def retrieve(self, request, pk=None):
        return Response({})


class TestSchema:
    def operation(self, viewset):
        from tests.django.drf.test_spectacular import generate_schema

        schema = generate_schema((viewset, "things"))
        return schema["paths"]["/things/"]["get"]

    def test_names_every_permission_the_checks_require_together(self):
        assert self.operation(Gadgets)["x-permissions"] == {
            "all_of": [
                {"any_of": [{"name": "a:b:c", "title": "a:b:c"}, {"name": "d:e:f", "title": "d:e:f"}]},
                {"name": "g:h:i", "title": "g:h:i"},
            ]
        }

    def test_one_check(self):
        assert self.operation(OnePermission)["x-permissions"] == {
            "all_of": [{"name": "widgets:see:widget", "title": "See widgets"}]
        }

    def test_none_where_no_permission_is_required(self):
        assert "x-permissions" not in self.operation(Open)

    def test_a_guard_on_its_actions_only(self):
        from tests.django.drf.test_spectacular import generate_schema

        paths = generate_schema((GuardedGadgets, "things"))["paths"]
        retrieve = next(operations["get"] for path, operations in paths.items() if path != "/things/")
        assert retrieve["x-permissions"] == {"all_of": [{"name": "a:b:c", "title": "a:b:c"}]}
        assert "x-permissions" not in paths["/things/"]["get"]
