"""The permissions app installed: migrate writes the declared permissions, and none of Django's own."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from isik.django.apps.permissions.backends import PermissionsBackend
from isik.django.apps.permissions.rows import rows_named, sentinel


def test_migrate_wrote_the_declared_ones_alone(db):
    assert sorted(Permission.objects.values_list("codename", flat=True)) == [
        "notices:read:notice",
        "notices:send:notice",
    ]
    assert set(Permission.objects.values_list("content_type", flat=True)) == {sentinel().pk}


def test_somebody_holds_what_they_re_granted_and_what_it_requires(db):
    person = get_user_model().objects.create(username="alice")
    person.user_permissions.add(*rows_named(["notices:send:notice"]))

    assert PermissionsBackend().get_all_permissions(person) == {"notices:send:notice", "notices:read:notice"}
