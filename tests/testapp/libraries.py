"""The test project's attachment libraries: one sweeping after a day, one keeping its files, one sweeping at once."""

from datetime import timedelta

from isik.django.apps.attachments.libraries import declare_library


LEGAL = declare_library(
    "legal",
    label="Legal documents",
    add_permission="testapp.add_legal",
    content_types=["image/png", "image/jpeg"],
    max_size=1000,
    sweep_after=timedelta(days=1),
)
SHARED = declare_library("shared", label="Shared")
DRAFTS = declare_library("drafts", label="Drafts", sweep_after=timedelta(0))
