"""A stand-in for schemas: each row's where by its pk, and entering one - "gone" refusing - as the hooks see it."""

from contextlib import contextmanager
from contextvars import ContextVar

from isik.django.apps.common.db.richtext import references as referencing


INSIDE = ContextVar("inside", default=None)
WHERES = {}


def where_of_row(row):
    return WHERES.get(str(row.pk))


@contextmanager
def enter(where):
    if where == "gone":
        raise referencing.TargetsGone
    token = INSIDE.set(where)
    try:
        yield
    finally:
        INSIDE.reset(token)
