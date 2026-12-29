# encrypted

`EncryptedField` is a `TextField` stored enciphered and read back in the clear, so a database dump doesn't carry the
secret off. Needs `isik[encrypted]`.

```python
from isik.django.apps.common.fields import EncryptedField, RefusePlaintext

class MailServer(BaseModel):
    password = EncryptedField()

    class Meta:
        triggers = [RefusePlaintext(name="password_enciphered", field="password")]
```

```python
ISIK = {"DJANGO": {"ENCRYPTION": {"KEYS": [env("CREDENTIAL_KEY")]}}}
```

- `ISIK['DJANGO']['ENCRYPTION']['KEYS']` is a list of Fernet keys. The first one enciphers and every one deciphers.
  To rotate, put a new key first and keep the old one until every value has been saved again. An empty key is no
  key, so `[""]` - an unset environment variable - is none. `SECRET_KEY` is never one: rotating a signing key
  mustn't cost every stored secret.
- A stored value is `fernet:` and the token. A value without the prefix - stored before the field enciphered it -
  reads as it stands. An empty value is stored as it is.
- Without a key the field refuses to store a value (`ImproperlyConfigured`). `plaintext_without_a_key=True` stores
  it in the clear instead, for a secret worth less than always having one. Such a column can't carry
  `RefusePlaintext`.
- Every value it's given is enciphered, even one starting with `fernet:`. A value reaches the field in the clear, and
  one that merely looked enciphered would be stored as it stands and never read back.
- A subclass is migrated by its own path, so a project's own encrypted field can subclass it and keep its
  migrations.

`encipher(text)` and `decipher(text)` are what the field stores and reads through, for a secret kept anywhere else.

`RefusePlaintext(name=..., field=...)` is a `BEFORE INSERT OR UPDATE` trigger refusing a non-empty value of that
field without the prefix - one a migration, a fixture or an `.update()` wrote past the field. It guards against
mistakes, not attackers: it can tell the prefix, not a cipher.

An enciphered column's history copies the ciphertext. Fernet enciphers each save afresh, so every save of the row
changes the column's stored value, and a history tracking it records a change at each save. To list a change of
the secret alone, track the history with a condition on the other fields.
