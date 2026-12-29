from rest_framework.routers import SimpleRouter

from isik.django.apps.scheduling.drf import ScheduledTaskViewSet


class AcmeTaskViewSet(ScheduledTaskViewSet):
    """The tasks of one partition's API."""

    def scheduling_partition(self):
        return "acme"


router = SimpleRouter()
router.register("scheduled-tasks", ScheduledTaskViewSet, basename="scheduled-task")
router.register("acme-tasks", AcmeTaskViewSet, basename="acme-task")
urlpatterns = router.urls
