from django.db import models

from isik._internal.translation import gettext_lazy


class Status(models.TextChoices):
    """A document version's: a draft, editable and deletable, or published - frozen from then on."""

    DRAFT = "draft", gettext_lazy("Draft")
    PUBLISHED = "published", gettext_lazy("Published")
