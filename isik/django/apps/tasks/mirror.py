"""After each migrate, every declared task has its row - its title as declared - and a task no longer declared is
retired: its row and runs kept, `retired_at` set."""

from django.utils import timezone

from isik.django.apps.tasks.declarations import declared
from isik.django.apps.tasks.swapping import get_task_model


def mirror_tasks(sender=None, **kwargs):
    """`post_migrate`'s receiver - and callable alone."""
    model = get_task_model()
    if model is None:
        return
    rows = model._default_manager
    for name, declaration in declared.items():
        rows.update_or_create(
            name=name, defaults={"title": str(declaration.title), "declared": True, "retired_at": None}
        )
    rows.filter(declared=True, retired_at__isnull=True).exclude(name__in=declared).update(retired_at=timezone.now())
