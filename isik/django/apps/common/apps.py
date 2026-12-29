import importlib

from django.apps import AppConfig

from isik.django.conf import django_setting


class CommonConfig(AppConfig):
    name = "isik.django.apps.common"
    # Not "common", the label Django would derive: a project's own `common` app wants that one.
    label = "isik_common"

    modules_to_initialize = [
        "isik.django.apps.common.db.lookups",
        # Imported for its @register side effect; a check has to be reachable by autodiscovery.
        "isik.django.apps.common.checks",
    ]

    def ready(self):
        from django.db.backends.signals import connection_created

        from isik.django.apps.common.db.constraints import install
        from isik.django.apps.common.db.history import _set_history_key

        for module in self.modules_to_initialize:
            importlib.import_module(module)
        import_references()
        connection_created.connect(_set_history_key, dispatch_uid="isik_history_key")
        # Last, so every model is final - including one that builds its own columns from a
        # `class_prepared` receiver of its own.
        install()


def import_references():
    """Imports the module registering the project's rich text references - see `richtext/references.py`."""
    references = django_setting("RICHTEXT", "REFERENCES")
    if references:
        importlib.import_module(references)
