import pytest
from cryptography.fernet import Fernet, InvalidToken
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, connection, transaction

from isik.django.apps.common.fields import EncryptedField, RefusePlaintext, decipher, encipher
from isik.django.conf import override_isik
from tests.testapp.models import Credential


pytestmark = pytest.mark.django_db

OLD, NEW = Fernet.generate_key().decode(), Fernet.generate_key().decode()


def stored(credential, column):
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT "{column}" FROM testapp_credential WHERE id = %s', [credential.pk])
        return cursor.fetchone()[0]


class TestEncipher:
    def test_round_trips_through_the_prefix(self):
        enciphered = encipher("secret")
        assert enciphered.startswith("fernet:")
        assert "secret" not in enciphered
        assert decipher(enciphered) == "secret"

    @pytest.mark.parametrize("text", [None, "", "never enciphered"])
    def test_what_it_never_wrote_reads_as_it_stands(self, text):
        assert decipher(text) == text

    def test_the_first_key_enciphers_and_every_one_deciphers(self):
        with override_isik(DJANGO={"ENCRYPTION": {"KEYS": [OLD]}}):
            before = encipher("secret")
        with override_isik(DJANGO={"ENCRYPTION": {"KEYS": [NEW.encode(), OLD]}}):
            after = encipher("secret")
            assert decipher(before) == decipher(after) == "secret"
        with override_isik(DJANGO={"ENCRYPTION": {"KEYS": [NEW]}}):
            assert decipher(after) == "secret"
            with pytest.raises(InvalidToken):
                decipher(before)

    @pytest.mark.parametrize("keys", [None, [], [""], ["", None]])
    def test_an_empty_key_is_no_key(self, keys):
        with override_isik(DJANGO={"ENCRYPTION": {"KEYS": keys}}), pytest.raises(ImproperlyConfigured) as raised:
            encipher("secret")
        assert str(raised.value) == (
            "ISIK['DJANGO']['ENCRYPTION']['KEYS'] holds no key, so there is nothing to encipher a stored secret with."
        )

    def test_an_empty_key_beside_one_is_left_out(self):
        with override_isik(DJANGO={"ENCRYPTION": {"KEYS": ["", OLD]}}):
            assert decipher(encipher("secret")) == "secret"


class TestEncryptedField:
    @pytest.fixture(autouse=True)
    def built_now(self):
        # The trigger the code builds today, not the one its migration installed.
        RefusePlaintext(name="password_enciphered", field="password").install(Credential)

    def test_takes_a_fields_own_arguments(self):
        field = EncryptedField("the secret", help_text="h")
        assert (field.verbose_name, field.help_text) == ("the secret", "h")

    def test_stores_enciphered_and_reads_in_the_clear(self):
        credential = Credential.objects.create(password="hunter2", note="")
        assert stored(credential, "password").startswith("fernet:")
        assert Credential.objects.get().password == "hunter2"
        assert stored(credential, "note") == ""

    def test_a_value_that_merely_looks_enciphered_is_enciphered_too(self):
        Credential.objects.create(password="fernet:not really")
        assert Credential.objects.get().password == "fernet:not really"

    def test_without_a_key_it_refuses_unless_told_to_go_clear(self):
        with override_isik(DJANGO={"ENCRYPTION": {"KEYS": []}}):
            credential = Credential.objects.create(note="link")
            assert stored(credential, "note") == "link"
            with pytest.raises(ImproperlyConfigured), transaction.atomic():
                Credential.objects.create(password="hunter2")
        assert Credential.objects.get().note == "link"

    def test_with_a_key_the_clear_one_enciphers(self):
        assert stored(Credential.objects.create(note="link"), "note").startswith("fernet:")

    def test_its_column_refuses_a_value_in_the_clear(self):
        credential = Credential.objects.create(password="hunter2")
        with pytest.raises(DatabaseError) as raised, transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("UPDATE testapp_credential SET password = 'clear' WHERE id = %s", [credential.pk])
        assert str(raised.value).splitlines()[0] == (
            '"password" takes enciphered values only, and this one arrived in the clear'
        )
        with connection.cursor() as cursor:
            cursor.execute("UPDATE testapp_credential SET password = '' WHERE id = %s", [credential.pk])

    def test_deconstructs_by_its_own_path_and_option(self):
        class ProjectField(EncryptedField):
            pass

        _name, path, _args, kwargs = ProjectField(plaintext_without_a_key=True).deconstruct()
        assert path.endswith(".<locals>.ProjectField")
        assert kwargs["plaintext_without_a_key"] is True
        assert "plaintext_without_a_key" not in EncryptedField().deconstruct()[3]
