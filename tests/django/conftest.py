"""Fixtures the Django layer's tests share across apps."""

import pytest

from isik.django.apps.common.db.richtext import references as referencing
from isik.django.conf import isik_areas
from tests.django.apps.common.db.richtext.wheres import INSIDE, WHERES, enter


@pytest.fixture
def wheres(settings):
    """{row pk: where} - REFERENCES_WHERE read by its dotted path, REFERENCES_ENTER given as itself."""
    areas = isik_areas(settings)
    areas.RICHTEXT = {
        **areas.RICHTEXT,
        "REFERENCES_WHERE": "tests.django.apps.common.db.richtext.wheres.where_of_row",
        "REFERENCES_ENTER": enter,
    }
    WHERES.clear()
    yield WHERES
    WHERES.clear()


@pytest.fixture
def inside(monkeypatch):
    """Where each of `referencing`'s reads ran: [(what, where)]."""
    seen = []
    for name in ("findable", "shown"):
        original = getattr(referencing, name)

        def recorded(*args, _name=name, _original=original, **kwargs):
            seen.append((_name, INSIDE.get()))
            return _original(*args, **kwargs)

        monkeypatch.setattr(referencing, name, recorded)
    for name in ("resolve", "visible"):
        original = getattr(referencing.Reference, name)

        def method(self, *args, _name=name, _original=original, **kwargs):
            seen.append((f"{type(self).kind}.{_name}", INSIDE.get()))
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(referencing.Reference, name, method)
    return seen
