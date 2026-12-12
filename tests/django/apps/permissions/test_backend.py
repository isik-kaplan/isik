import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser, Group

from isik.django.apps.permissions.backends import PermissionsBackend
from isik.django.apps.permissions.declarations import PermissionDeclaration, PermissionVocabulary
from isik.django.apps.permissions.rows import rows_named, sync_permissions
from isik.django.conf import isik_areas
from tests.django.apps.permissions.declared import Permission as Declared
from tests.testapp.models import EmailUser


VOCABULARY = PermissionVocabulary(Declared.declared())


class Backend(PermissionsBackend):
    vocabulary = VOCABULARY


@pytest.fixture
def backend(db):
    sync_permissions(Declared.declared())
    return Backend()


@pytest.fixture
def alice(db):
    return EmailUser.objects.create(username="alice", email="alice@example.com")


def granted(user, *names):
    user.user_permissions.add(*rows_named(names))


def fresh(user):
    return EmailUser.objects.get(pk=user.pk)


def test_authenticates_nobody(backend, alice):
    assert backend.authenticate(None, username="alice@example.com", password="x") is None


class TestItsVocabulary:
    def test_its_own_where_set(self):
        assert Backend().get_vocabulary() is VOCABULARY

    def test_the_settings_otherwise(self, settings):
        isik_areas(settings).PERMISSIONS = {"DECLARATIONS": "tests.django.apps.permissions.declared.Permission"}

        assert list(PermissionsBackend().get_vocabulary().by_name) == list(VOCABULARY.by_name)


class TestWhatSomebodyHolds:
    def test_what_they_re_granted_with_what_it_requires(self, backend, alice):
        granted(alice, "widgets:edit:widget")

        assert backend.get_user_permissions(alice) == {"widgets:edit:widget"}
        assert backend.get_all_permissions(alice) == {"widgets:edit:widget", "widgets:see:widget"}
        assert backend.has_perm(alice, "widgets:see:widget")
        assert not backend.has_perm(alice, "site:manage:settings")

    def test_what_their_groups_are(self, backend, alice):
        group = Group.objects.create(name="editors")
        group.permissions.add(*rows_named(["site:manage:settings"]))
        alice.groups.add(group)

        assert backend.get_group_permissions(alice) == {"site:manage:settings"}
        assert backend.get_all_permissions(alice) == {"site:manage:settings"}

    def test_only_rows_under_the_sentinel(self, backend, alice):
        from django.contrib.auth.models import Permission
        from django.contrib.contenttypes.models import ContentType

        elsewhere = Permission.objects.create(
            content_type=ContentType.objects.get_for_model(Group), codename="widgets:see:widget", name="x"
        )
        alice.user_permissions.add(elsewhere)
        group = Group.objects.create(name="editors")
        group.permissions.add(elsewhere)
        alice.groups.add(group)

        assert (backend.get_user_permissions(alice), backend.get_group_permissions(alice)) == (set(), set())

    def test_a_superuser_every_row_written(self, backend, alice):
        alice.is_superuser = True
        sync_permissions([Declared.WIDGETS_SEE_WIDGET, PermissionDeclaration("other:realm:only", label="x")])

        assert backend.get_user_permissions(alice) == {"widgets:see:widget", "other:realm:only"}
        assert backend.get_group_permissions(alice) == {"widgets:see:widget", "other:realm:only"}

    def test_nothing_of_an_object(self, backend, alice):
        granted(alice, "widgets:see:widget")

        assert backend.get_user_permissions(alice, obj=alice) == set()
        assert backend.get_all_permissions(alice, obj=alice) == set()

    def test_nothing_for_somebody_inactive(self, backend, alice):
        granted(alice, "widgets:see:widget")
        alice.is_active = False

        assert backend.get_user_permissions(alice) == set()
        assert backend.get_all_permissions(alice) == set()
        assert backend.has_module_perms(alice, "widgets") is False

    def test_an_inactive_ones_nothing_isnt_kept(self, backend, alice):
        granted(alice, "widgets:see:widget")
        alice = fresh(alice)
        alice.is_active = False
        assert backend.get_all_permissions(alice) == set()

        alice.is_active = True

        assert backend.get_all_permissions(alice) == {"widgets:see:widget"}

    def test_nothing_for_nobody(self, backend):
        assert backend.get_user_permissions(AnonymousUser()) == set()
        assert backend.get_all_permissions(AnonymousUser()) == set()


class TestATokensScopes:
    def test_narrow_what_they_hold(self, backend, alice):
        granted(alice, "widgets:edit:widget", "site:manage:settings")
        alice.token_scopes = {"widgets:edit:widget"}

        assert backend.get_all_permissions(alice) == {"widgets:edit:widget", "widgets:see:widget"}

    def test_reach_what_their_scopes_only_require(self, backend, alice):
        granted(alice, "widgets:edit:widget")
        alice.token_scopes = {"widgets:edit:widget"}

        assert backend.has_perm(alice, "widgets:see:widget")

    def test_none_narrow_them_to_nothing(self, backend, alice):
        granted(alice, "widgets:edit:widget")
        alice.token_scopes = set()

        assert backend.get_all_permissions(alice) == set()

    def test_give_nothing_beyond_what_they_hold(self, backend, alice):
        granted(alice, "widgets:see:widget")
        alice.token_scopes = {"widgets:edit:widget"}

        assert backend.get_all_permissions(alice) == {"widgets:see:widget"}

    def test_by_a_hook_of_the_projects_own(self, backend, alice):
        class Narrowing(Backend):
            def scopes(self, user):
                return {"widgets:see:widget"}

        granted(alice, "widgets:edit:widget")

        assert Narrowing().get_all_permissions(alice) == {"widgets:see:widget"}


class TestTheCache:
    def test_reads_the_rows_once(self, backend, alice, django_assert_num_queries):
        granted(alice, "widgets:see:widget")
        alice = fresh(alice)
        backend.get_all_permissions(alice)

        with django_assert_num_queries(0):
            backend.get_all_permissions(alice)
            backend.has_perm(alice, "widgets:see:widget")

    def test_read_afresh_once_deleted(self, backend, alice):
        alice = fresh(alice)
        assert backend.get_all_permissions(alice) == set()
        granted(alice, "widgets:see:widget")

        del alice._isik_permissions

        assert backend.get_all_permissions(alice) == {"widgets:see:widget"}

    def test_keeps_each_narrowing_apart_reading_the_rows_once(self, backend, alice, django_assert_num_queries):
        granted(alice, "widgets:edit:widget")
        alice = fresh(alice)
        assert backend.get_all_permissions(alice) == {"widgets:edit:widget", "widgets:see:widget"}

        alice.token_scopes = {"widgets:see:widget"}
        with django_assert_num_queries(0):
            assert backend.get_all_permissions(alice) == {"widgets:see:widget"}
        del alice.token_scopes
        assert backend.get_all_permissions(alice) == {"widgets:edit:widget", "widgets:see:widget"}

    def test_keeps_each_realm_apart(self, backend, alice):
        realms = iter(["one", "one", "two", "two"])

        class Realms(Backend):
            def cache_realm(self):
                return next(realms)

            def user_permission_names(self, user):
                return {self.cache_realm()}

        realmed = Realms()

        assert realmed.get_user_permissions(alice) == {"one"}
        assert realmed.get_user_permissions(alice) == {"two"}


class TestModulePermissions:
    def test_whether_any_held_is_about_the_app(self, backend, alice):
        granted(alice, "widgets:see:widget")

        assert backend.has_module_perms(alice, "widgets") is True
        assert backend.has_module_perms(alice, "site") is False

    def test_by_the_vocabularys_own_format(self, alice):
        class Dotted(PermissionVocabulary):
            def validate_name(self, name):
                pass

            def module_of(self, name):
                return name.split(".")[0]

        class DottedBackend(PermissionsBackend):
            vocabulary = Dotted([])

            def user_permission_names(self, user):
                return {"widgets.see"}

            def group_permission_names(self, user):
                return set()

        assert DottedBackend().has_module_perms(alice, "widgets") is True


class TestAsync:
    def test_each_answers_as_its_sync_one(self, backend, alice):
        granted(alice, "widgets:edit:widget")
        group = Group.objects.create(name="editors")
        group.permissions.add(*rows_named(["widgets:see:widget"]))
        alice.groups.add(group)
        alice = fresh(alice)

        async def asked():
            return (
                await backend.aget_user_permissions(alice),
                await backend.aget_group_permissions(alice),
                await backend.aget_all_permissions(alice),
                await backend.ahas_perm(alice, "widgets:see:widget"),
                await backend.ahas_module_perms(alice, "widgets"),
                await backend.aget_all_permissions(alice, obj=alice),
                await backend.aget_user_permissions(alice, obj=alice),
                await backend.aget_group_permissions(alice, obj=alice),
                await backend.ahas_perm(alice, "widgets:see:widget", obj=alice),
            )

        assert async_to_sync(asked)() == (
            {"widgets:edit:widget"},
            {"widgets:see:widget"},
            {"widgets:edit:widget", "widgets:see:widget"},
            True,
            True,
            set(),
            set(),
            set(),
            False,
        )
