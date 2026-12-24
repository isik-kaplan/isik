"""The reference use model isik ships - swapped out by `ISIK['DJANGO']['REFERENCES']['USE_MODEL']` for a project
owning it, see `bases.py`."""

from isik._internal.translation import gettext_lazy
from isik.django.apps.references.bases import AbstractReferenceUse
from isik.django.apps.references.swapping import USE_MODEL


class ReferenceUse(AbstractReferenceUse):
    class Meta(AbstractReferenceUse.Meta):
        db_table = "isik_reference_use"
        swappable = USE_MODEL
        verbose_name = gettext_lazy("reference use")
        verbose_name_plural = gettext_lazy("reference uses")
