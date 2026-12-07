"""The swapped project's attachment library."""

from isik.django.apps.attachments.libraries import declare_library


LEGAL = declare_library("legal", label="Legal")
