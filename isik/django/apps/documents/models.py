"""The document models isik ships - swapped out by `ISIK['DJANGO']['DOCUMENTS']` for a project owning them, see
`bases.py`."""

from isik._internal.translation import gettext_lazy
from isik.django.apps.documents.bases import AbstractDocument, AbstractDocumentText, AbstractDocumentVersion
from isik.django.apps.documents.swapping import DOCUMENT_MODEL, TEXT_MODEL, VERSION_MODEL


class Document(AbstractDocument):
    class Meta(AbstractDocument.Meta):
        db_table = "isik_document"
        swappable = DOCUMENT_MODEL
        verbose_name = gettext_lazy("document")
        verbose_name_plural = gettext_lazy("documents")


class DocumentVersion(AbstractDocumentVersion):
    class Meta(AbstractDocumentVersion.Meta):
        db_table = "isik_document_version"
        swappable = VERSION_MODEL
        verbose_name = gettext_lazy("document version")
        verbose_name_plural = gettext_lazy("document versions")


class DocumentText(AbstractDocumentText):
    class Meta(AbstractDocumentText.Meta):
        db_table = "isik_document_text"
        swappable = TEXT_MODEL
        verbose_name = gettext_lazy("document text")
        verbose_name_plural = gettext_lazy("document texts")
