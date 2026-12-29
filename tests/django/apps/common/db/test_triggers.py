"""ignore_triggers(): a write refused inside it raises its own error, and the transaction goes on."""

import pgtrigger
import pytest
from django.db import InternalError, ProgrammingError, connection, transaction

from isik.django.apps.common.db import ignore_triggers
from tests.testapp.models import Credential, Vault


pytestmark = pytest.mark.django_db

REFUSED = "arrived in the clear"
OTHER = f"{Vault.pgh_event_model._meta.label}:digest_hashed_columns"


def write_in_the_clear():
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {Credential._meta.db_table} (id, password, note) VALUES (gen_random_uuid(), 'clear', '')"
        )


def test_a_refused_write_raises_its_own_error_and_the_transaction_goes_on():
    with pytest.raises(ProgrammingError, match=REFUSED), ignore_triggers(OTHER):
        write_in_the_clear()

    assert Credential.objects.count() == 0


def test_pgtrigger_ignore_alone_loses_it():
    # What ignore_triggers() is for: ignore()'s closing statement runs in the aborted transaction.
    with pytest.raises(InternalError, match="current transaction is aborted"), transaction.atomic():
        with pgtrigger.ignore(OTHER):
            write_in_the_clear()


def test_naming_none_ignores_every_trigger():
    with ignore_triggers():
        write_in_the_clear()

    assert Credential.objects.count() == 1
