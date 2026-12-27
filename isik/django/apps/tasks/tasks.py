from celery import shared_task

from isik.django.apps.tasks import sweeps
from isik.django.apps.tasks.declarations import NOTHING_DONE


def _done(found):
    return found if any(found.values()) else NOTHING_DONE


@shared_task(name="isik.tasks.clean_up")
def clean_up():
    return _done(sweeps.clean_up())


@shared_task(name="isik.tasks.sweep")
def sweep():
    return _done(sweeps.sweep())
