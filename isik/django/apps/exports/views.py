"""
`download`, the view handing a person their export's zip - mounted by the project, under its own path:

    path("exports/<uuid:pk>/download/", download, name="export-download")

It answers 404 to everyone `may_download()` refuses, so whether an export exists says nothing.
"""

from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404

from isik.django.apps.exports.exporting import may_download
from isik.django.apps.exports.swapping import get_export_model


def download(request, pk):
    """The export `pk`'s zip, as an attachment - to its person alone, while it's kept."""
    try:
        export = get_export_model()._default_manager.filter(pk=pk).first()
    except (ValidationError, ValueError):
        export = None
    if export is None or not may_download(request.user, export):
        raise Http404
    return FileResponse(export.file.open(), as_attachment=True, filename=f"export-{export.ready_at:%Y-%m-%d}.zip")
