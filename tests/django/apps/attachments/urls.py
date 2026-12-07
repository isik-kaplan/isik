from rest_framework.routers import SimpleRouter

from isik.django.apps.attachments.drf import AttachmentViewSet


router = SimpleRouter()
router.register("attachments", AttachmentViewSet, basename="attachment")
urlpatterns = router.urls
