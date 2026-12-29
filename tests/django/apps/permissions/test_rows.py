import pytest
from django.contrib.auth.management import create_permissions
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.db.models.signals import post_migrate
from django.test.utils import CaptureQueriesContext

from isik.django.apps.permissions import rows
from isik.django.apps.permissions.declarations import PermissionDeclaration
from isik.django.apps.permissions.rows import (
    CREATE_PERMISSIONS,
    disconnect_default_permissions,
    names_of,
    rows_named,
    sentinel,
    sync_permissions,
)
from tests.django.apps.permissions.declared import DELETED, deleting
from tests.django.apps.permissions.declared import Permission as Declared


class NowhereRouter:
    """Every query not told its database goes to one there isn't."""

    def db_for_read(self, model, **hints):
        return "nowhere"

    db_for_write = db_for_read


@pytest.fixture
def routed_nowhere(db, settings):
    sync_permissions(Declared.declared())
    settings.DATABASE_ROUTERS = [f"{__name__}.NowhereRouter"]


def written():
    return dict(Permission.objects.filter(content_type=sentinel()).order_by("codename").values_list("codename", "name"))


def test_djangos_own_rows_under_the_sentinel_go_as_stale(db):
    assert Permission.objects.filter(content_type=sentinel(), codename="add_permission").exists()

    sync_permissions(Declared.declared())

    assert not Permission.objects.filter(content_type=sentinel(), codename="add_permission").exists()


def test_the_sentinel_is_auth_permissions_own_content_type(db):
    assert (sentinel().app_label, sentinel().model) == ("auth", "permission")


def test_the_sentinel_is_read_afresh(db, django_assert_num_queries):
    sentinel()

    with django_assert_num_queries(1):
        sentinel()


class TestSyncing:
    def test_writes_a_row_for_each_one(self, db):
        sync_permissions(Declared.declared())

        assert written() == {
            "site:manage:settings": "Change the site's settings",
            "widgets:edit:widget": "Edit widgets",
            "widgets:see:widget": "See widgets",
        }

    def test_rewrites_only_a_changed_label(self, db, django_assert_num_queries):
        sync_permissions(Declared.declared())
        renamed = PermissionDeclaration("widgets:see:widget", label="Look at widgets")
        kept = Permission.objects.get(codename="widgets:edit:widget")

        # The sentinel, the rows, one update - and nothing else.
        with django_assert_num_queries(3):
            sync_permissions([renamed, Declared.WIDGETS_EDIT_WIDGET, Declared.SITE_MANAGE_SETTINGS])

        assert written()["widgets:see:widget"] == "Look at widgets"
        assert Permission.objects.get(codename="widgets:edit:widget").pk == kept.pk

    def test_a_lazy_label_is_written_as_its_text(self, db):
        from django.utils.translation import gettext_lazy

        sync_permissions([PermissionDeclaration("a:a:a", label=gettext_lazy("Lazy"))])
        sync_permissions([PermissionDeclaration("a:a:a", label=gettext_lazy("Lazy"))])

        assert written() == {"a:a:a": "Lazy"}

    def test_deletes_those_no_longer_declared_inside_ignore(self, db):
        sync_permissions(Declared.declared())
        DELETED.clear()

        sync_permissions([Declared.WIDGETS_SEE_WIDGET], ignore=deleting)

        assert written() == {"widgets:see:widget": "See widgets"}
        assert DELETED == ["entered", "left"]

    def test_enters_nothing_with_nothing_to_delete(self, db):
        sync_permissions(Declared.declared())
        DELETED.clear()

        sync_permissions(Declared.declared(), ignore=deleting)

        assert DELETED == []

    def test_leaves_other_content_types_rows_alone(self, db):
        group = ContentType.objects.get_for_model(Group)
        other = Permission.objects.create(content_type=group, codename="widgets:see:widget", name="Elsewhere")

        sync_permissions([])
        sync_permissions(Declared.declared())

        assert Permission.objects.get(pk=other.pk).name == "Elsewhere"

    def test_its_deletes_savepoint_on_the_database_its_given(self, db, monkeypatch):
        sync_permissions(Declared.declared())
        atomic, given = rows.transaction.atomic, []

        def recorded(*args, **kwargs):
            given.append((args, kwargs))
            return atomic(*args, **kwargs)

        monkeypatch.setattr(rows.transaction, "atomic", recorded)
        sync_permissions([Declared.WIDGETS_SEE_WIDGET], ignore=deleting, using="default")

        # Ours, around the delete - which opens its own after it.
        assert given[0] == ((), {"using": "default"})

    def test_on_the_database_its_given(self, db, routed_nowhere):
        renamed = PermissionDeclaration("widgets:see:widget", label="Look at widgets")

        with CaptureQueriesContext(connection) as queries:
            sync_permissions([renamed, Declared.WIDGETS_EDIT_WIDGET], using="default")

        assert rows_named(["widgets:see:widget"], using="default").get().name == "Look at widgets"
        under = ContentType.objects.db_manager("default").get(app_label="auth", model="permission")
        assert sentinel("default") == under
        (update,) = [query["sql"] for query in queries if query["sql"].startswith("UPDATE")]
        # Only the label: a project's trigger may hold a row's codename and content type as they are.
        assert ('"codename"' in update, '"content_type_id"' in update) == (False, False)


def test_rows_named_are_those_under_the_sentinel(db):
    sync_permissions(Declared.declared())
    Permission.objects.create(
        content_type=ContentType.objects.get_for_model(Group), codename="widgets:see:widget", name="Elsewhere"
    )

    found = rows_named([Declared.WIDGETS_SEE_WIDGET, "site:manage:settings", "x:x:x"])

    assert sorted(row.codename for row in found) == ["site:manage:settings", "widgets:see:widget"]
    assert {row.content_type for row in found} == {sentinel()}


def test_names_of_grants_sorted(db):
    sync_permissions(Declared.declared())
    group = Group.objects.create(name="editors")
    group.permissions.set(rows_named(["widgets:see:widget", "site:manage:settings"]))

    assert names_of(group.permissions) == ["site:manage:settings", "widgets:see:widget"]


class TestDisconnecting:
    @pytest.fixture(autouse=True)
    def connected(self, monkeypatch):
        monkeypatch.setattr(rows, "_stopped", set())
        yield
        post_migrate.connect(create_permissions, dispatch_uid=CREATE_PERMISSIONS)

    def connected_uids(self):
        return [entry[0][0] for entry in post_migrate.receivers]

    def test_stops_djangos_own_permissions(self):
        disconnect_default_permissions()

        assert CREATE_PERMISSIONS not in self.connected_uids()

    def test_once_stopped_a_second_call_passes(self):
        disconnect_default_permissions()

        disconnect_default_permissions()

        assert rows._stopped == {CREATE_PERMISSIONS}

    def test_refuses_where_there_was_nothing_to_stop(self):
        post_migrate.disconnect(dispatch_uid=CREATE_PERMISSIONS)

        with pytest.raises(
            ImproperlyConfigured,
            match=(
                r"^Nothing is connected to post_migrate as django\.contrib\.auth\.management\.create_permissions, so "
                r"Django's own permissions would be written - install django\.contrib\.auth before the app "
                r"disconnecting it\.$"
            ),
        ):
            disconnect_default_permissions()
