from celery import shared_task

from isik.django.apps.tasks import sweeps
from isik.django.apps.tasks.declarations import done_or_nothing


@shared_task(name="isik.tasks.clean_up")
def clean_up():
    return done_or_nothing(sweeps.clean_up())


@shared_task(name="isik.tasks.sweep")
def sweep():
    return done_or_nothing(sweeps.sweep())
