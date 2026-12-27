from rest_framework.routers import SimpleRouter

from isik.django.apps.tasks.drf import TaskRunViewSet, TaskViewSet


router = SimpleRouter()
router.register("tasks", TaskViewSet, basename="tasks")
router.register("task-runs", TaskRunViewSet, basename="task-runs")
urlpatterns = router.urls
