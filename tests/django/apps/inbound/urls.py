from django.urls import include, path

from isik.django.apps.inbound import mail_reports
from isik.django.apps.inbound.views import inbound_urls


urlpatterns = [path("in/email/", mail_reports.receive), path("in/", include(inbound_urls()))]
