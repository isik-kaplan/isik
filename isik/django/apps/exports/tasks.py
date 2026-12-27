"""The exports app's Celery tasks: `isik.exports.build`, sent for each export asked for, and `isik.exports.sweep`,
declared as the scheduled task (`isik.django.scheduling`) the project gives a schedule."""

from isik._internal import check_extra


check_extra("celery", "celery")

from celery import shared_task  # noqa: E402

from isik.django.apps.exports import exporting  # noqa: E402
from isik.django.apps.tasks.declarations import done_or_nothing  # noqa: E402
from isik.django.celery.tasks import HistoryContextTask  # noqa: E402


@shared_task(base=HistoryContextTask, name="isik.exports.build")
def build(pk):
    exporting.build_export(pk)


@shared_task(base=HistoryContextTask, name="isik.exports.sweep")
def sweep():
    return done_or_nothing(exporting.sweep_exports())
