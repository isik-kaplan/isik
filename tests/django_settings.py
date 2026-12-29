"""
Real Django settings used to run the test suite, not a project template. Connection
details come from the environment so the same settings work locally and in CI.
"""

import getpass
import os
from datetime import timedelta

from isik.django.apps.notifications.exemptions import ScheduledElsewhere


SECRET_KEY = "not-a-secret-just-for-tests"

DEBUG = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "isik_test"),
        "USER": os.environ.get("POSTGRES_USER", getpass.getuser()),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", ""),
        "PORT": os.environ.get("POSTGRES_PORT", ""),
    }
}

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    # ArrayField, which an effect's UNION column is.
    "django.contrib.postgres",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.admin",
    "dalf",
    "django_object_actions",
    "pgtrigger",
    "pghistory",
    "rest_framework",
    "drf_spectacular",
    "isik.django.apps.common",
    "isik.django.apps.feedback",
    "isik.django.apps.tags",
    # Both claim apps, so both claims are tested - a project installs one (see get_claim_model()).
    "isik.django.apps.idempotency.by_reference",
    "isik.django.apps.idempotency.with_body",
    "isik.django.apps.notifications",
    "isik.django.apps.notifications.audience",
    "isik.django.apps.features",
    "isik.django.apps.sync",
    "isik.django.apps.inbound",
    "isik.django.apps.accounts",
    "isik.django.apps.scheduling",
    "isik.django.apps.attachments",
    "isik.django.apps.documents",
    "isik.django.apps.references",
    "isik.django.apps.billing",
    "isik.django.apps.exports",
    "isik.django.apps.tasks",
    "tests.testapp",
]

# testapp ships real migrations (tests/testapp/migrations) rather than --run-syncdb:
# syncdb'd apps are created before migrated apps' migrations run, which breaks the
# FK from Note to ContentType.

MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(os.path.dirname(__file__), "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = []

USE_TZ = True

STATIC_URL = "/static/"
MEDIA_URL = "/media/"
MEDIA_ROOT = os.path.join(os.path.dirname(__file__), "media")


DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# USERNAME_FIELD = "email" here - see tests/testapp/models.py.
AUTH_USER_MODEL = "testapp.EmailUser"

REST_FRAMEWORK = {
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
    ],
    # A project documenting its API with drf-spectacular sets it, and what extend_schema() decorates binds to
    # it when the decorated module is imported.
    "DEFAULT_SCHEMA_CLASS": "isik.django.drf.spectacular.AutoSchema",
}

TIPTAP_SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "tiptap_schema.json")
RICHTEXT_SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "richtext_tiptap_schema.json")

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "exports": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "task_files": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
}

ISIK = {
    "DJANGO": {
        "FEEDBACK": {"COMMENTS_TIPTAP_SCHEMA_PATH": TIPTAP_SCHEMA_PATH},
        "RICHTEXT": {"SCHEMA_PATH": RICHTEXT_SCHEMA_PATH, "REFERENCES": "tests.testapp.references"},
        "SESSIONS": {"HEADER_NAME": "X-Session-Key"},
        # Test keys, nothing's secret.
        "HISTORY": {"DIGEST_KEY": "history digest test key"},
        "ENCRYPTION": {"KEYS": ["SE8WhO6kU2nKJWyUp89BEeN4jqvAtwWB_ix4KI97164="]},
        "NOTIFICATIONS": {
            "PROJECT_NAME": "Testapp",
            # Where the actor lives - the schema a multi-schema project would say.
            "NOTICE_CONTEXT_KEYS": ("user", "schema"),
            "FAN_OUT_BY": ScheduledElsewhere(
                reason="each test runs the fan-out it needs itself, with no beat or worker"
            ),
        },
        "ACCOUNTS": {"DELETION_AFTER": timedelta(days=14), "ERASURES": "tests.testapp.erasures"},
        "SCHEDULING": {"TASKS": "tests.testapp.scheduled_tasks"},
        "ATTACHMENTS": {"LIBRARIES": "tests.testapp.libraries"},
        "INBOUND": {
            "SOURCES": "tests.testapp.inbound_sources",
            "BOUNCE_ADAPTER": "stalwart",
            "BOUNCE_WEBHOOK_KEY": "stalwart-test-key",
            "BACKOFF": (60, 300),
            "STRANDED_AFTER": timedelta(minutes=10),
        },
        "FEATURES": {
            "SETTINGS": "tests.testapp.feature_settings",
            "GRANT_SOURCES": ("manual", "trial", "subscription", "revenuecat"),
            "OVERRIDES_MODEL": "testapp.UserOverrides",
        },
        "TASKS": {
            "TASK_MODEL": "testapp.Task",
            "RUN_MODEL": "testapp.TaskRun",
            "DECLARATIONS": "tests.testapp.declared_tasks",
            # Every other test's tasks leave no runs; the tasks app's own tests say otherwise where they need to.
            "UNDECLARED": "never",
            "STORAGE": "task_files",
        },
        "EXPORTS": {
            "MODEL": "testapp.DataExport",
            "STORAGE": "exports",
            "EVERY": timedelta(days=1),
            "KEEP_FOR": timedelta(days=7),
            "EXPORTED": "tests.testapp.exported",
        },
        "BILLING": {
            "BACKEND": "isik.django.apps.billing.revenuecat.RevenueCat",
            "OPTIONS": {"SECRETS": ["revenuecat-test-secret"]},
            "ENTITLEMENTS": {"pro": "webhooks", "early": "beta"},
            "PRODUCTS": {"acme_lifetime": ["long_lived_tokens", "webhooks"]},
            "LEEWAY": timedelta(days=1),
            "PERIODS": {"acme_monthly": "monthly", "acme_yearly": "yearly"},
            "SUBSCRIPTION_MODEL": "testapp.Subscription",
        },
        # A real sender, which isik's pytest plugin makes the locmem one for the run.
        "SMS": {
            "default": {
                "BACKEND": "isik.django.sms.backends.twilio.SMSBackend",
                "OPTIONS": {"account_sid": "ACtest", "auth_token": "token", "from_": "+14155550100"},
            },
        },
    },
}
