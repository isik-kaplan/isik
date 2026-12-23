"""
Signals of an export - for the project to tell the person, by mail to their own address, with a link to
`views.download`:

- `export_ready(sender=export model, export)` - its zip is written; it's kept until `export.expires_at`.
- `export_failed(sender=export model, export)` - it couldn't be written; `export.error` says what went wrong, briefly.

Each is sent once the transaction writing it commits.
"""

from django.dispatch import Signal


export_ready = Signal()
export_failed = Signal()
