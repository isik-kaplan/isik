"""
What writes an export's zip - `ISIK['DJANGO']['EXPORTS']['BACKEND']`: `Zip`, or a subclass of it adding what a law
asks for that isn't a row - a cover letter, the purposes data is held for, what a third party holds:

    class Export(Zip):
        index_template = "privacy/export.html"

        def extra_files(self, user):
            return [("purposes.txt", render_to_string("privacy/purposes.txt").encode())]

A zip holds `index.html`, the page the person reads; `<topic>.json` for each topic, a list of its rows; and each
row's files at `files/<topic>/<row id>/<field>/<name>`. Two files at one path fail the export.
"""

import json
import posixpath
import shutil
import unicodedata
import zipfile
from dataclasses import dataclass, field

from django.core.files import File
from django.core.serializers.json import DjangoJSONEncoder
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language

from isik._internal.translation import gettext as _
from isik.django.apps.exports import registry


# How a topic's JSON is written: indented, and its text as text - a person's name reads as it's spelled.
READABLE = {"indent": 2, "ensure_ascii": False}


@dataclass
class Topic:
    """One topic of an export: its name (its JSON file's), its heading, its rows, and its files - (path, file)."""

    name: str
    label: str
    rows: list
    files: list = field(default_factory=list)


def safe_name(name):
    """
    `name` as one part of a path in a zip: its last part, without control characters - so unpacking it writes
    nowhere but where it's put. "file" when nothing is left.
    """
    last = str(name).replace("\\", "/").split("/")[-1]
    kept = "".join(char for char in last if unicodedata.category(char)[0] != "C").strip()
    return kept if kept not in ("", ".", "..") else "file"


def safe_path(path):
    """`path`, each part of it a `safe_name()`."""
    return posixpath.join(*(safe_name(part) for part in str(path).replace("\\", "/").split("/") if part))


class Zip:
    """Writes a person's export: each registered model a topic, the page they read, and what `extra_files` adds."""

    index_template = "isik/exports/index.html"

    def topics(self, user):
        """Every registered model holding a person's rows, as a `Topic` of `user`'s."""
        found = []
        for registered in registry.exports.values():
            if registered.nothing:
                continue
            rows = list(registered.rows_of(user))
            files = [
                (
                    posixpath.join(
                        "files", registered.name, safe_name(row.pk), safe_name(each.field.name), safe_name(each.name)
                    ),
                    each,
                )
                for row in rows
                for each in registered.files_of(row)
            ]
            found.append(
                Topic(registered.name, registered.heading, [registered.dict_of(row, user) for row in rows], files)
            )
        return found

    def extra_files(self, user):
        """Files beyond the topics - (path in the zip, bytes or a File). None unless a subclass adds them."""
        return []

    def index_context(self, user, topics):
        """What `index_template` is rendered with - its words in the active language."""
        written_at = timezone.localtime()
        return {
            "user": user,
            "topics": topics,
            "written_at": written_at,
            "language": get_language() or "en",
            "title": _("Your data"),
            "intro": _(
                "Written %(when)s. Each section below is also a JSON file beside this page, and the files you "
                "uploaded are under files/."
            )
            % {"when": date_format(written_at, "DATETIME_FORMAT")},
            "nothing": _("Nothing."),
        }

    def write(self, export, out):
        """Writes `export`'s zip to `out`, a binary file."""
        user = export.user
        topics = self.topics(user)
        written = set()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:

            def put(path, content):
                path = safe_path(path)
                if path in written:
                    raise ValueError(_("Two files would be written at %(path)s in the zip.") % {"path": path})
                written.add(path)
                if isinstance(content, bytes):
                    archive.writestr(path, content)
                    return
                with content.open() as source, archive.open(path, "w") as target:
                    shutil.copyfileobj(source, target)

            put("index.html", render_to_string(self.index_template, self.index_context(user, topics)).encode())
            for topic in topics:
                put(
                    f"{topic.name}.json",
                    json.dumps(topic.rows, cls=DjangoJSONEncoder, **READABLE).encode(),
                )
                for path, each in topic.files:
                    put(path, each)
            for path, content in self.extra_files(user):
                put(path, content if isinstance(content, (bytes, File)) else bytes(content))
