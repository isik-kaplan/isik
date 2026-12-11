from django.apps import apps
from django.db import connection


def test_every_index_name_fits_django_s_limit():
    # models.E034 - Django checks it only when the checks are run against a database, as migrate runs them.
    too_long = [
        error.msg
        for model in apps.get_models()
        if model.__module__.startswith("isik.")
        for index in model._meta.indexes
        for error in index.check(model, connection)
        if error.id == "models.E034"
    ]

    assert too_long == []
