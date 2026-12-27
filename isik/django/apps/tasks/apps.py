from django.apps import AppConfig
from django.db.models.signals import post_migrate

from isik._internal.translation import gettext_lazy
from isik.django.apps.tasks.swapping import set_defaults


# Before any model or migration is loaded, so a migration reading the swappable setting finds it.
set_defaults()


class TasksConfig(AppConfig):
    name = "isik.django.apps.tasks"
    label = "isik_tasks"
    verbose_name = gettext_lazy("Tasks")

    def ready(self):
        from celery.signals import before_task_publish, task_postrun, task_prerun, task_revoked

        from isik.django.apps.accounts.signals import account_deleted
        from isik.django.apps.tasks import (
            checks,  # noqa: F401 - registers the checks
            runs,
            tasks,  # noqa: F401 - registers isik.tasks.clean_up
        )
        from isik.django.apps.tasks.declarations import import_declarations_module
        from isik.django.apps.tasks.mirror import mirror_tasks

        import_declarations_module()
        post_migrate.connect(mirror_tasks, sender=self, dispatch_uid="isik_tasks_mirror")
        before_task_publish.connect(runs.published, dispatch_uid="isik_tasks_published")
        task_prerun.connect(runs.started, dispatch_uid="isik_tasks_started")
        task_postrun.connect(runs.finished, dispatch_uid="isik_tasks_finished")
        task_revoked.connect(runs.revoked, dispatch_uid="isik_tasks_revoked")
        account_deleted.connect(runs.account_deleted, dispatch_uid="isik_tasks_forget")
