from rest_framework.routers import SimpleRouter

from isik.django.apps.common.db.richtext.references_drf import ReferenceViewSet


class PagedReferenceViewSet(ReferenceViewSet):
    page_size = 2


router = SimpleRouter()
router.register("references", PagedReferenceViewSet, basename="reference")
urlpatterns = router.urls
