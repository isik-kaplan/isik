"""
Text stored enciphered and read back in the clear: `EncryptedField`, the `encipher()`/`decipher()` it stores and reads
through, and `RefusePlaintext`, the trigger refusing a value that reaches its column in the clear.

The keys are `ISIK['DJANGO']['ENCRYPTION']['KEYS']`, a list of Fernet keys: the first enciphers, every one deciphers,
so a key is rotated by putting a new one first and keeping the old one until every value is enciphered again.
`SECRET_KEY` is never one of them - rotating a signing key is an ordinary thing to do, and it mustn't cost every
stored secret.

    ISIK = {"DJANGO": {"ENCRYPTION": {"KEYS": [env("CREDENTIAL_KEY")]}}}

Needs `isik[encrypted]`.
"""

import pgtrigger
from django.core.exceptions import ImproperlyConfigured
from django.db import models

from isik._internal.translation import gettext as _
from isik.django.conf import django_setting


PREFIX = "fernet:"


def encryption_keys():
    """The keys configured, an empty one left out - none means there is nothing to encipher with."""
    return [key for key in django_setting("ENCRYPTION", "KEYS") or () if key]


def _cipher():
    from cryptography.fernet import Fernet, MultiFernet

    keys = encryption_keys()
    if not keys:
        raise ImproperlyConfigured(
            _(
                "ISIK['DJANGO']['ENCRYPTION']['KEYS'] holds no key, so there is nothing to encipher a stored "
                "secret with."
            )
        )
    return MultiFernet([Fernet(key) for key in keys])


def encipher(text):
    """`text` enciphered with the first key, prefixed `fernet:`."""
    return PREFIX + _cipher().encrypt(text.encode()).decode()


def decipher(text):
    """What `encipher()` was given, by whichever key enciphered it; text it never wrote reads as it stands."""
    if not text or not text.startswith(PREFIX):
        return text
    return _cipher().decrypt(text.removeprefix(PREFIX).encode()).decode()


class EncryptedField(models.TextField):
    """
    Text stored enciphered (`encipher()`) and read back in the clear (`decipher()`), so a database dump doesn't carry
    it off. A value stored before the field enciphered it - without the prefix - reads as it stands. An empty value
    is stored as it is.

        password = EncryptedField()

    Without a key it refuses to store a value, unless `plaintext_without_a_key=True`, which stores it in the clear -
    for a secret worth less than always having one. Pair a refusing one with `RefusePlaintext` on the model, which
    stops a migration, a fixture or an `.update()` from reaching the column in the clear.

    A subclass is migrated by its own path, so a project's own encrypted field can become one and keep its
    migrations.
    """

    PREFIX = PREFIX

    def __init__(self, *args, plaintext_without_a_key=False, **kwargs):
        self.plaintext_without_a_key = plaintext_without_a_key
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.plaintext_without_a_key:
            kwargs["plaintext_without_a_key"] = True
        return name, path, args, kwargs

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        # Never skipped as "already enciphered": a value arrives here in the clear, and one that merely starts with the
        # prefix would be stored as it stands and never read back.
        if not value or (self.plaintext_without_a_key and not encryption_keys()):
            return value
        return encipher(value)

    def from_db_value(self, value, expression, connection):
        return decipher(value)


class RefusePlaintext(pgtrigger.Trigger):
    """
    A BEFORE INSERT OR UPDATE trigger refusing a non-empty value of the `EncryptedField` named `field` that isn't
    enciphered - written by a migration, a fixture or an `.update()` past the field. It guards against mistakes, not
    attackers: it can tell the prefix, not a cipher.

        class Meta:
            triggers = [RefusePlaintext(name="password_enciphered", field="password")]
    """

    when = pgtrigger.Before
    operation = pgtrigger.Insert | pgtrigger.Update

    def __init__(self, *, field, **kwargs):
        self.field = field
        super().__init__(**kwargs)

    def get_func(self, model):
        field = model._meta.get_field(self.field)
        column = field.column
        return f"""
            IF NEW."{column}" <> '' AND NEW."{column}" NOT LIKE '{field.PREFIX}%' THEN
                RAISE EXCEPTION '"{column}" takes enciphered values only, and this one arrived in the clear';
            END IF;
            RETURN NEW;
        """
