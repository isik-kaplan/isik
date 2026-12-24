"""Registering a person's data, model by model, and what a zip holds of it."""

import io
import json
import zipfile

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.core.files.base import ContentFile
from django.db import models

from isik.django.apps.exports import conf, registry
from isik.django.apps.exports.backends import Topic, Zip, safe_name, safe_path
from isik.django.apps.exports.exporting import delete_zip
from isik.django.apps.exports.registry import YOU, exported, import_exported_module, register_isiks_own
from isik.django.conf import isik_areas
from tests.testapp.models import DataExport, EmailUser, Parcel, Upload, Widget


pytestmark = pytest.mark.django_db


class TestRegistering:
    def test_by_its_key_to_the_user(self, registered):
        found = exported("testapp.Widget")

        assert (found.lookup(), found.nothing, found.secret, found.fields) == ("owner", False, (), None)
        assert registered["testapp.Widget"] is found

    def test_a_class_by_its_label(self, registered):
        assert exported(Widget, label="Gadgets").model == "testapp.Widget"

    def test_its_heading_its_label_or_its_plural_name(self, registered):
        assert exported(Widget, label="Gadgets").heading == "Gadgets"
        assert exported(Widget).heading == "widgets"

    def test_its_name_its_label_lower_cased(self, registered):
        assert exported("testapp.EmailUser").name == "testapp.emailuser"

    def test_the_user_model_by_itself(self, registered):
        assert exported(EmailUser).lookup() == "pk"

    def test_via_and_rows_not_both(self, registered):
        with pytest.raises(ImproperlyConfigured) as refused:
            exported(Parcel, via="sender", rows=lambda user: Parcel.objects.none())

        assert str(refused.value) == "testapp.Parcel's rows are found by via or by rows, not both."

    def test_two_keys_need_a_via(self, registered):
        with pytest.raises(ImproperlyConfigured) as refused:
            exported(Parcel).lookup()

        assert str(refused.value) == "testapp.Parcel has 2 keys to the user model - name the person's with via=."

    def test_fields_and_secret_kept_as_tuples(self, registered):
        found = exported(Upload, fields=["id", "owner"], secret=["api_password"])

        assert (found.fields, found.secret) == (("id", "owner"), ("api_password",))


class TestRows:
    def test_found_by_via(self, alice, bob, registered):
        mine = Parcel.objects.create(sender=alice, recipient=bob)
        Parcel.objects.create(sender=bob, recipient=alice)

        assert list(exported(Parcel, via="sender").rows_of(alice)) == [mine]

    def test_found_by_rows(self, alice, registered):
        assert exported(Parcel, rows=lambda user: [user]).rows_of(alice) == [alice]

    def test_fields_left_out_when_secret(self, alice, registered):
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"x", name="a.txt"), api_password="pw")

        assert exported(Upload, secret=["file"]).dict_of(upload, alice) == {"id": upload.pk, "owner": YOU}

    def test_a_secret_kept_where_fields_names_it(self, alice, registered):
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"x", name="a.txt"), api_password="pw")

        assert exported(Upload, fields=["api_password"]).dict_of(upload, alice) == {"api_password": "pw"}

    def test_a_field_of_a_secret_class_left_out(self, alice, settings, registered):
        isik_areas(settings).EXPORTS = {
            **isik_areas(settings).EXPORTS,
            "SECRET_FIELDS": ["django.db.models.EmailField"],
        }

        assert "email" not in exported(EmailUser).dict_of(alice, alice)

    def test_serialized_its_own_way(self, alice, registered):
        assert exported(EmailUser, serialize=lambda user: {"who": user.username}).dict_of(alice, alice) == {
            "who": "alice"
        }

    def test_keys(self, alice, bob, registered):
        parcel = Parcel.objects.create(sender=alice, recipient=bob)

        assert exported(Parcel, via="sender", fields=["sender", "recipient"]).dict_of(parcel, alice) == {
            "sender": YOU,
            "recipient": None,
        }
        assert exported(EmailUser, fields=["manager"]).dict_of(alice, alice) == {"manager": None}

    def test_a_key_to_another_model_its_rows_id(self, alice):
        key = models.ForeignKey(Group, on_delete=models.CASCADE)
        key.set_attributes_from_name("group")
        group = Group.objects.create(name="staff")

        assert registry._value(key, type("Row", (), {"group_id": group.pk})(), alice) == str(group.pk)
        assert registry._value(key, type("Row", (), {"group_id": None})(), alice) is None

    def test_a_file_by_its_name(self, alice, registered):
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"x", name="a.txt"))
        empty = Upload(owner=alice)

        assert exported(Upload, fields=["file"]).dict_of(upload, alice) == {"file": upload.file.name.rsplit("/", 1)[-1]}
        assert exported(Upload, fields=["file"]).dict_of(empty, alice) == {"file": None}

    def test_files_its_filefields_with_a_file(self, alice, registered):
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"x", name="a.txt"))

        assert exported(Upload).files_of(upload) == [upload.file]
        assert exported(Upload).files_of(Upload(owner=alice)) == []

    def test_files_its_own_way(self, alice, registered):
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"x", name="a.txt"))

        assert exported(Upload, files=lambda row: [row.file, None]).files_of(upload) == [upload.file]


class TestIsiksOwn:
    def test_with_every_app_installed(self, registered):
        registered.clear()

        register_isiks_own()

        assert {label: (entry.via, entry.nothing, entry.secret) for label, entry in registered.items()} == {
            "testapp.DataExport": (None, True, ()),
            "isik_references.ReferenceUse": (None, True, ()),
            "isik_notifications_audience.Subscription": (None, False, ()),
            "isik_notifications_audience.InboxItem": (None, False, ()),
            "isik_notifications_audience.Device": (None, False, ("token", "p256dh", "auth")),
            "isik_features.FeatureGrant": ("holder", False, ()),
            "testapp.UserOverrides": ("holder", False, ()),
            "idempotency_by_reference.IdempotencyClaim": (None, True, ()),
            "idempotency_with_body.IdempotencyClaimWithBody": (None, True, ()),
        }
        assert registered["isik_notifications_audience.InboxItem"].fields == (
            "id",
            "kind",
            "variant",
            "subject_label",
            "subject_id",
            "context",
            "payload",
            "read_at",
            "created_at",
        )
        assert [registered[label].heading for label in registered if not registered[label].nothing] == [
            "Notification preferences",
            "Notifications",
            "Devices",
            "Features granted",
            "Settings",
        ]

    def test_with_none_installed(self, registered, settings, monkeypatch):
        registered.clear()
        monkeypatch.setattr("isik.django.apps.exports.swapping.get_export_model", lambda: None)
        monkeypatch.setattr("django.apps.apps.is_installed", lambda app: False)

        register_isiks_own()

        assert registered == {}

    def test_grants_held_by_something_else_not_a_persons(self, registered, monkeypatch):
        registered.clear()
        monkeypatch.setattr("isik.django.apps.features.swapping.get_holder_model", lambda: Group)

        register_isiks_own()

        assert "isik_features.FeatureGrant" not in registered
        assert "testapp.UserOverrides" not in registered

    def test_overrides_where_the_project_has_them(self, registered, monkeypatch):
        registered.clear()
        monkeypatch.setattr("isik.django.apps.features.swapping.get_overrides_model", lambda: None)

        register_isiks_own()

        assert "isik_features.FeatureGrant" in registered
        assert "testapp.UserOverrides" not in registered


class TestTheProjectsModule:
    def test_imported_where_named(self, settings, monkeypatch):
        imported = []
        monkeypatch.setattr(registry, "import_module", imported.append)

        import_exported_module()

        assert imported == ["tests.testapp.exported"]

    def test_none_unless_named(self, settings, monkeypatch):
        isik_areas(settings).EXPORTS = {
            key: value for key, value in isik_areas(settings).EXPORTS.items() if key != "EXPORTED"
        }
        imported = []
        monkeypatch.setattr(registry, "import_module", imported.append)

        import_exported_module()

        assert imported == []


class TestNames:
    @pytest.mark.parametrize(
        ("name", "safe"),
        [
            ("notes.txt", "notes.txt"),
            ("../../etc/passwd", "passwd"),
            ("C:\\Windows\\evil.exe", "evil.exe"),
            ("a\x00b\x1fc\u200e.txt", "abc.txt"),
            ("  spaced  ", "spaced"),
            ("..", "file"),
            (".", "file"),
            ("dir/", "file"),
            ("\x07", "file"),
        ],
    )
    def test_one_part_without_control_characters(self, name, safe):
        assert safe_name(name) == safe

    def test_a_path_each_part_safe(self):
        assert safe_path("/files/../a\x00/b.txt") == "files/file/a/b.txt"

    def test_a_backslash_a_folder(self):
        assert safe_path("purposes\\why.md") == "purposes/why.md"


def unzipped(backend, export):
    out = io.BytesIO()
    backend.write(export, out)
    archive = zipfile.ZipFile(out)
    return {name: archive.read(name) for name in archive.namelist()}


class TestZip:
    def test_a_topic_per_registered_model_holding_rows(self, alice, registered):
        registered.clear()
        exported(EmailUser, fields=["username"], label="You")
        exported(Widget, nothing=True)

        assert Zip().topics(alice) == [Topic("testapp.emailuser", "You", [{"username": "alice"}], [])]

    def test_each_files_folder_its_field(self, alice, registered):
        registered.clear()
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"one", name="a.txt"))
        exported(Upload, fields=["id"])
        name = upload.file.name.rsplit("/", 1)[-1]

        files = unzipped(Zip(), DataExport.objects.create(user=alice))

        assert files[f"files/testapp.upload/{upload.pk}/file/{name}"] == b"one"

    def test_two_files_at_one_path_refused(self, alice, registered):
        registered.clear()
        upload = Upload.objects.create(owner=alice, file=ContentFile(b"one", name="a.txt"))
        exported(Upload, files=lambda row: [row.file, row.file], fields=["id"])
        name = upload.file.name.rsplit("/", 1)[-1]

        with pytest.raises(ValueError) as refused:
            unzipped(Zip(), DataExport.objects.create(user=alice))

        assert (
            str(refused.value)
            == f"Two files would be written at files/testapp.upload/{upload.pk}/file/{name} in the zip."
        )

    def test_extra_files_added(self, alice, registered):
        registered.clear()
        exported(EmailUser, fields=["username"])

        class Letter(Zip):
            def extra_files(self, user):
                return [
                    ("letter.txt", b"Dear " + user.username.encode()),
                    ("purposes/why.md", File(io.BytesIO(b"why"), name="why.md")),
                    ("raw", bytearray(b"raw")),
                    ("README", b"one"),
                ]

        files = unzipped(Letter(), DataExport.objects.create(user=alice))

        assert (files["letter.txt"], files["purposes/why.md"], files["raw"]) == (b"Dear alice", b"why", b"raw")
        assert files["README"] == b"one"

    def test_none_extra_unless_added(self, alice):
        assert Zip().extra_files(alice) == []

    def test_the_page_escaped(self, alice, registered):
        registered.clear()
        alice.first_name = "<script>alert(1)</script>"
        alice.save()
        exported(EmailUser, fields=["first_name"], label="<b>You</b>")
        exported(Widget, label="Gadgets")

        page = unzipped(Zip(), DataExport.objects.create(user=alice))["index.html"].decode()

        assert "<script>" not in page
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
        assert "&lt;b&gt;You&lt;/b&gt;" in page
        assert '<a href="testapp.emailuser.json">testapp.emailuser.json</a>' in page
        assert "<p>Nothing.</p>" in page
        assert '<html lang="en-us">' in page or '<html lang="en">' in page
        assert "<title>Your data</title>" in page

    def test_the_json_each_rows_fields(self, alice, registered):
        registered.clear()
        exported(EmailUser, fields=["username", "date_joined", "first_name"])
        alice.first_name = "Işık"
        alice.save()

        rows = json.loads(unzipped(Zip(), DataExport.objects.create(user=alice))["testapp.emailuser.json"])

        assert rows == [
            {
                "username": "alice",
                "date_joined": alice.date_joined.isoformat()[:23] + "Z",
                "first_name": "Işık",
            }
        ]

    def test_a_subclass_names_its_page(self, alice, registered, tmp_path, settings):
        registered.clear()
        (tmp_path / "page.html").write_text("{{ title }} for {{ user.username }}: {{ topics|length }}")
        settings.TEMPLATES = [{**settings.TEMPLATES[0], "DIRS": [str(tmp_path)]}]

        class Page(Zip):
            index_template = "page.html"

        assert unzipped(Page(), DataExport.objects.create(user=alice))["index.html"] == b"Your data for alice: 0"


def test_the_backend_unless_set():
    assert type(conf.backend()) is Zip


class TestReady:
    def test_its_zip_deleted_with_it_where_there_is_a_model(self, registered):
        from django.apps import apps
        from django.db.models.signals import post_delete

        post_delete.disconnect(delete_zip, sender=DataExport)

        apps.get_app_config("isik_exports").ready()

        assert post_delete.has_listeners(DataExport)
        # Its receiver hears its own model alone - a widget has no zip.
        Widget.objects.create(name="gone").delete()

    def test_nothing_connected_without_one(self, registered, monkeypatch):
        from django.apps import apps
        from django.db.models.signals import post_delete

        post_delete.disconnect(delete_zip, sender=DataExport)
        monkeypatch.setattr("isik.django.apps.exports.swapping.get_export_model", lambda: None)
        try:
            apps.get_app_config("isik_exports").ready()

            assert not post_delete.has_listeners(DataExport)
        finally:
            monkeypatch.undo()
            apps.get_app_config("isik_exports").ready()


class TestThePage:
    def test_its_words_and_when(self, alice):
        from django.utils import timezone
        from django.utils.formats import date_format

        before = timezone.now()
        context = Zip().index_context(alice, ["a topic"])

        assert before <= context["written_at"] <= timezone.now()
        assert set(context) == {"user", "topics", "written_at", "language", "title", "intro", "nothing"}
        assert (context["user"], context["topics"], context["language"]) == (alice, ["a topic"], "en-us")
        assert (context["title"], context["nothing"]) == ("Your data", "Nothing.")
        assert context["intro"] == (
            f"Written {date_format(timezone.localtime(context['written_at']), 'DATETIME_FORMAT')}. Each section below "
            "is also a JSON file beside this page, and the files you uploaded are under files/."
        )

    def test_english_with_no_language_active(self, alice):
        from django.utils import translation

        with translation.override(None):
            assert Zip().index_context(alice, [])["language"] == "en"


class TestTheZipsBytes:
    def test_compressed_and_each_json_indented_as_written(self, alice, registered):
        registered.clear()
        exported(EmailUser, fields=["first_name"])
        alice.first_name = "Işık"
        alice.save()
        out = io.BytesIO()

        Zip().write(DataExport.objects.create(user=alice), out)

        archive = zipfile.ZipFile(out)
        assert archive.getinfo("testapp.emailuser.json").compress_type == zipfile.ZIP_DEFLATED
        assert archive.read("testapp.emailuser.json") == '[\n  {\n    "first_name": "Işık"\n  }\n]'.encode()


class TestTheModelsSetting:
    def test_named_in_the_setting(self, monkeypatch, settings):
        from isik.django.apps.exports import swapping
        from isik.django.conf import SWAPPABLE_SETTINGS

        monkeypatch.delattr(settings, swapping.EXPORT_MODEL)
        monkeypatch.delitem(SWAPPABLE_SETTINGS, swapping.EXPORT_MODEL)

        swapping.set_defaults()

        assert getattr(settings, swapping.EXPORT_MODEL) == "testapp.DataExport"
        assert SWAPPABLE_SETTINGS[swapping.EXPORT_MODEL] == ("EXPORTS", "MODEL")

    def test_none_unless_named(self, monkeypatch, settings):
        from isik.django.apps.exports import swapping

        monkeypatch.delattr(settings, swapping.EXPORT_MODEL)

        assert swapping.get_export_model() is None
        assert swapping.get_export_model.__module__ == "isik.django.apps.exports.swapping"
