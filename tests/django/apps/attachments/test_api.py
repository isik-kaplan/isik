"""The attachments over REST - each library's rules and permissions holding, as the functions hold them."""

import uuid

import pytest
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from isik.django.apps.attachments.drf import AttachmentViewSet, _own_exemptions
from isik.django.apps.attachments.files import libraries_of, store_attachment
from isik.django.apps.attachments.models import Attachment, AttachmentUse
from isik.django.conf import isik_with
from tests.testapp.libraries import DRAFTS, LEGAL, SHARED
from tests.testapp.models import Brochure, EmailUser


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def urls(settings, monkeypatch, tmp_path):
    settings.ROOT_URLCONF = "tests.django.apps.attachments.urls"
    settings.ISIK = isik_with(DJANGO={"IDEMPOTENCY": {"CLAIM_MODEL": "idempotency_by_reference.IdempotencyClaim"}})
    settings.MEDIA_ROOT = str(tmp_path)
    monkeypatch.setitem(connection.settings_dict, "ATOMIC_REQUESTS", True)


class KeyedClient(APIClient):
    """Every write under a key of its own - the API asks for it."""

    def generic(self, method, path, *args, headers=None, **kwargs):
        if method in ("POST", "PATCH", "DELETE"):
            headers = {"Idempotency-Key": str(uuid.uuid4()), **(headers or {})}
        return super().generic(method, path, *args, headers=headers, **kwargs)


@pytest.fixture
def staff(db):
    return EmailUser.objects.create(username="staff", email="staff@example.com", is_staff=True)


@pytest.fixture
def client(staff):
    client = KeyedClient()
    client.force_authenticate(staff)
    return client


def may_change_legal(user):
    permission, _ = Permission.objects.get_or_create(
        codename="add_legal", content_type=ContentType.objects.get_for_model(Brochure), defaults={"name": "Add legal"}
    )
    user.user_permissions.add(permission)
    return EmailUser.objects.get(pk=user.pk)


def stored(name="a.png", libraries=(SHARED,), content_type="image/png"):
    return store_attachment(
        SimpleUploadedFile(name, b"bytes", content_type=content_type), libraries=libraries, name=name
    )


def url(attachment=None, action=""):
    return "/attachments/" + (f"{attachment.pk}/" if attachment else "") + (f"{action}/" if action else "")


def upload(client, name="a.png", content_type="image/png", **data):
    file = SimpleUploadedFile(name, b"bytes", content_type=content_type)
    return client.post(url(), {"file": file, **data}, format="multipart")


class TestWhoMay:
    def test_a_stranger_and_someone_not_staff(self):
        assert APIClient().get(url()).status_code in (401, 403)
        client = APIClient()
        client.force_authenticate(EmailUser.objects.create(username="b", email="b@example.com"))
        assert client.get(url()).status_code == 403


class TestReading:
    def test_a_list_newest_first_with_their_libraries(self, client):
        first = stored("a.png", libraries=[LEGAL, SHARED])
        second = stored("b.png", libraries=[])

        body = client.get(url()).json()

        assert [each["id"] for each in body] == [str(second.pk), str(first.pk)]
        assert body[1] == {
            "id": str(first.pk),
            "name": "a.png",
            "alt": "",
            "content_type": "image/png",
            "size": 5,
            "url": f"/media/attachments/{first.pk}/a.png",
            "libraries": ["legal", "shared"],
            "unused_since": body[1]["unused_since"],
            "created_at": body[1]["created_at"],
        }
        assert body[1]["unused_since"] is not None

    def test_filtered_by_library_type_and_use(self, client):
        legal = stored("a.png", libraries=[LEGAL])
        jpeg = stored("b.jpg", content_type="image/jpeg")
        pdf = stored("c.pdf", content_type="application/pdf")
        Brochure.objects.create(cover=jpeg)

        def ids(query):
            return sorted(each["id"] for each in client.get(url() + query).json())

        assert ids("?library=legal") == [str(legal.pk)]
        assert ids("?content_type=image/jpeg") == [str(jpeg.pk)]
        assert ids("?content_type=image/*") == sorted([str(legal.pk), str(jpeg.pk)])
        assert ids("?unused=true") == sorted([str(legal.pk), str(pdf.pk)])
        assert ids("?unused=1") == sorted([str(legal.pk), str(pdf.pk)])
        assert ids("?unused=false") == [str(jpeg.pk)]

    def test_one_with_what_shows_it(self, client):
        attachment = stored()
        brochure = Brochure.objects.create(cover=attachment)

        response = client.get(url(attachment))

        assert response.json()["uses"] == [{"model": "testapp.Brochure", "id": str(brochure.pk), "field": "cover"}]
        assert response["ETag"]

    def test_its_uses_by_row_then_field(self, client):
        attachment = stored()
        for holder, field in (("h1", "b"), ("h1", "a"), ("h0", "c")):
            AttachmentUse.objects.create(
                attachment=attachment, holder_label="testapp.brochure", holder_id=holder, field=field
            )

        uses = client.get(url(attachment)).json()["uses"]

        assert [(each["id"], each["field"]) for each in uses] == [("h0", "c"), ("h1", "a"), ("h1", "b")]

    def test_one_shown_by_a_model_no_longer_installed(self, client):
        attachment = stored()
        Brochure.objects.create(cover=attachment)
        AttachmentUse.objects.update(holder_label="gone.brochure")

        assert client.get(url(attachment)).json()["uses"][0]["model"] == "gone.brochure"


class TestUploading:
    def test_into_libraries_where_the_view_puts_its_uploads(self, client):
        response = upload(client, libraries=["shared", "drafts"], alt="A thing")

        assert response.status_code == 201
        attachment = Attachment.objects.get()
        assert response.json()["id"] == str(attachment.pk)
        assert response.json()["uses"] == []
        assert (attachment.alt, attachment.storage, attachment.path) == (
            "A thing",
            "default",
            f"attachments/{attachment.pk}/a.png",
        )
        assert libraries_of(attachment) == {"shared", "drafts"}

    def test_named_and_where_a_subclass_puts_them(self, client, monkeypatch):
        monkeypatch.setattr(AttachmentViewSet, "upload_to", "files")

        upload(client, libraries=["shared"], name="b.png")

        attachment = Attachment.objects.get()
        assert (attachment.name, attachment.path) == ("b.png", f"files/{attachment.pk}/b.png")

    def test_where_a_field_puts_them_in_its_libraries_alone(self, client):
        response = upload(client, libraries=["drafts"], field="testapp.Brochure.cover")

        assert response.status_code == 400
        assert response.json()["code"] == "library"
        assert upload(client, libraries=["shared"], field="testapp.Brochure.cover").status_code == 201

    @pytest.mark.parametrize("field", ["testapp.Brochure.id", "testapp.Brochure.gone", "testapp.Gone.x", "nodots"])
    def test_a_field_showing_none_is_refused(self, client, field):
        response = upload(client, libraries=["shared"], field=field)

        assert response.status_code == 400
        assert response.json()["field"] == [f"{field} is no field showing attachments."]

    def test_a_library_never_declared_is_refused(self, client):
        response = upload(client, libraries=["nope"])

        assert response.status_code == 400
        assert response.json()["libraries"] == {"0": ["No library called nope is declared."]}

    def test_a_library_s_rules_and_permission(self, client, staff):
        assert upload(client, libraries=["legal"]).status_code == 403
        refused = upload(may_change_legal_client(staff), libraries=["legal"], content_type="image/gif")

        assert refused.status_code == 400
        assert refused.json()["code"] == "content_type"
        assert not Attachment.objects.exists()


def may_change_legal_client(staff):
    client = KeyedClient()
    client.force_authenticate(may_change_legal(staff))
    return client


class TestChanging:
    def test_renaming_and_new_alt_text_ask_its_etag(self, client):
        attachment = stored()

        assert client.patch(url(attachment), {"name": "b.png"}).status_code == 428
        etag = client.get(url(attachment))["ETag"]
        response = client.patch(url(attachment), {"name": "b.png", "alt": "New"}, headers={"If-Match": etag})

        assert response.status_code == 200
        assert (response.json()["name"], response.json()["alt"]) == ("b.png", "New")
        saved = Attachment.objects.get()
        assert (saved.name, saved.alt, saved.path) == ("b.png", "New", f"attachments/{attachment.pk}/b.png")

    def test_alt_alone(self, client):
        attachment = stored()
        etag = client.get(url(attachment))["ETag"]

        client.patch(url(attachment), {"alt": "Only"}, headers={"If-Match": etag})

        assert (Attachment.objects.get().name, Attachment.objects.get().alt) == ("a.png", "Only")

    def test_name_alone(self, client):
        attachment = stored()
        Attachment.objects.filter(pk=attachment.pk).update(alt="Kept")
        etag = client.get(url(attachment))["ETag"]

        client.patch(url(attachment), {"name": "b.png"}, headers={"If-Match": etag})

        assert (Attachment.objects.get().name, Attachment.objects.get().alt) == ("b.png", "Kept")

    def test_alt_text_writes_its_alt_alone(self, client):
        attachment = stored()
        etag = client.get(url(attachment))["ETag"]

        with CaptureQueriesContext(connection) as queries:
            client.patch(url(attachment), {"alt": "Only"}, headers={"If-Match": etag})

        writes = [query["sql"] for query in queries if query["sql"].startswith('UPDATE "isik_attachment"')]
        assert len(writes) == 1
        assert '"alt"' in writes[0] and '"unused_since"' not in writes[0]

    def test_a_name_that_s_none_is_refused(self, client):
        attachment = stored()
        etag = client.get(url(attachment))["ETag"]

        response = client.patch(url(attachment), {"name": ""}, format="json", headers={"If-Match": etag})

        assert response.status_code == 400
        assert response.json() == {"name": ["This field may not be blank."]}

    def test_a_rename_asks_each_library_s_permission(self, client):
        attachment = stored(libraries=(SHARED, LEGAL))
        etag = client.get(url(attachment))["ETag"]

        response = client.patch(url(attachment), {"name": "b.png"}, headers={"If-Match": etag})

        assert response.status_code == 403
        assert Attachment.objects.get().name == "a.png"

    def test_a_name_taken_is_refused(self, client):
        stored("b.png")
        attachment = stored("a.png")
        etag = client.get(url(attachment))["ETag"]

        response = client.patch(url(attachment), {"name": "B.png"}, headers={"If-Match": etag})

        assert response.status_code == 400
        assert response.json() == {
            "detail": "The library shared has a file called B.png already.",
            "code": "name_taken",
        }


class TestTheLibraries:
    def test_joining_and_leaving_ask_no_etag(self):
        exempt = AttachmentViewSet.precondition_exempt_actions

        assert exempt["add_library"] is exempt["remove_library"]
        assert _own_exemptions().reason == (
            "has a library hold the file or let it go - the state it names, so two people racing agree"
        )

    def test_adding_and_removing(self, client):
        attachment = stored()

        added = client.post(url(attachment, "add-library"), {"library": "drafts"})
        assert (added.status_code, added.json()["libraries"]) == (200, ["drafts", "shared"])
        removed = client.post(url(attachment, "remove-library"), {"library": "shared"})
        assert removed.json()["libraries"] == ["drafts"]

    def test_refused_by_a_rule_a_use_or_a_permission(self, client):
        attachment = stored(libraries=[LEGAL])
        Brochure.objects.create(cover=attachment)
        stored("a.png", libraries=[DRAFTS])

        assert client.post(url(attachment, "remove-library"), {"library": "legal"}).status_code == 403
        assert client.post(url(attachment, "add-library"), {"library": "nope"}).json() == {
            "library": ["No library called nope is declared."]
        }
        assert client.post(url(attachment, "add-library"), {"library": "drafts"}).json()["code"] == "name_taken"

    def test_a_use_reaching_it_through_that_library_alone(self, client, staff):
        attachment = stored(libraries=[LEGAL])
        Brochure.objects.create(cover=attachment)

        response = may_change_legal_client(staff).post(url(attachment, "remove-library"), {"library": "legal"})

        assert (response.status_code, response.json()["code"]) == (400, "in_use")


class TestDeleting:
    def test_one_unused_asks_its_etag(self, client):
        attachment = stored()

        assert client.delete(url(attachment)).status_code == 428
        response = client.delete(url(attachment), headers={"If-Match": client.get(url(attachment))["ETag"]})

        assert response.status_code == 204
        assert not Attachment.objects.exists()

    def test_one_in_a_library_the_person_may_not_change_is_refused(self, client):
        attachment = stored(libraries=[LEGAL])

        response = client.delete(url(attachment), headers={"If-Match": client.get(url(attachment))["ETag"]})

        assert response.status_code == 403
        assert Attachment.objects.exists()

    def test_one_in_use_is_refused(self, client):
        attachment = stored()
        Brochure.objects.create(cover=attachment)

        response = client.delete(url(attachment), headers={"If-Match": client.get(url(attachment))["ETag"]})

        assert (response.status_code, response.json()["code"]) == (400, "in_use")
        assert Attachment.objects.exists()


def test_a_refusal_keeps_its_shape_under_isik_s_exception_handler(client, settings):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "EXCEPTION_HANDLER": "isik.django.drf.error_handling.exception_handler",
    }
    stored("b.png")
    attachment = stored("a.png")
    etag = client.get(url(attachment))["ETag"]

    response = client.patch(url(attachment), {"name": "B.png"}, headers={"If-Match": etag})

    assert (response.status_code, response.json()["code"]) == (400, "name_taken")
    assert response.json()["detail"] == "The library shared has a file called B.png already."
