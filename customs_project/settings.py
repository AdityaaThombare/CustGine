"""
Django settings for the Unified Customs & Trade Logistics Clearing Engine.

This module is the PRODUCTION-SAFE baseline: DEBUG is off unless explicitly
enabled, secrets must come from the environment, CORS is closed by default and
the HTTPS/cookie hardening switches are on. Local development and the demo use
`customs_project.settings_dev`, which relaxes only what a laptop needs.
"""
from pathlib import Path
from datetime import timedelta

from decouple import config, Csv
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = config("DEBUG", default=False, cast=bool)
SECRET_KEY = config("SECRET_KEY", default="")
ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="localhost,127.0.0.1", cast=Csv())
CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="", cast=Csv())

if not DEBUG:
    _weak = (
        not SECRET_KEY or len(SECRET_KEY) < 32
        or SECRET_KEY.lower().startswith(("placeholder", "changeme", "django-insecure", "dev-only"))
    )
    if _weak:
        raise ImproperlyConfigured(
            "SECRET_KEY is missing or weak. Set a random value of at least 32 characters "
            "in the environment (see .env.example) or use customs_project.settings_dev for local work."
        )

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # third-party
    "rest_framework",
    "rest_framework_simplejwt",
    "django_filters",
    "corsheaders",
    # local
    "customs",
    "portal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",  # i18n: Hindi/English switch
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "customs.middleware.AuditUserMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "customs_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "portal.context_processors.portal",
            ],
        },
    },
]

WSGI_APPLICATION = "customs_project.wsgi.application"

# ---------------------------------------------------------------------------
# Database (PostgreSQL — required; the workflow triggers in sql/ are PL/pgSQL
# and will not work on SQLite/MySQL without rewriting)
# ---------------------------------------------------------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config("POSTGRES_DB", default="customs_engine"),
        "USER": config("POSTGRES_USER", default="customs_user"),
        "PASSWORD": config("POSTGRES_PASSWORD", default=""),
        "HOST": config("POSTGRES_HOST", default="localhost"),
        "PORT": config("POSTGRES_PORT", default="5432"),
    }
}

AUTH_USER_MODEL = "customs.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Web authentication (server-rendered portals use Django sessions + CSRF;
# the REST API keeps JWT)
# ---------------------------------------------------------------------------
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/portal/"
LOGOUT_REDIRECT_URL = "/accounts/login/"

SESSION_COOKIE_AGE = config("SESSION_COOKIE_AGE", default=60 * 60 * 8, cast=int)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = config("SESSION_COOKIE_SECURE", default=not DEBUG, cast=bool)
CSRF_COOKIE_SECURE = config("CSRF_COOKIE_SECURE", default=not DEBUG, cast=bool)

# Transport hardening (production). Terminate TLS at the proxy and forward
# X-Forwarded-Proto; set SECURE_SSL_REDIRECT=False only for plain-HTTP demos.
SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=not DEBUG, cast=bool)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if config("TRUST_PROXY_SSL_HEADER", default=not DEBUG, cast=bool) else None
SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default=0 if DEBUG else 31536000, cast=int)
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# Failed-login lockout (see portal.views.auth)
LOGIN_MAX_FAILURES = config("LOGIN_MAX_FAILURES", default=5, cast=int)
LOGIN_LOCKOUT_SECONDS = config("LOGIN_LOCKOUT_SECONDS", default=15 * 60, cast=int)

EMAIL_BACKEND = config("EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = config("EMAIL_HOST", default="localhost")
EMAIL_PORT = config("EMAIL_PORT", default=25, cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=False, cast=bool)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="no-reply@customs.invalid")

# ---------------------------------------------------------------------------
# i18n — Hindi/English per GIGW (Government of India Guidelines for Websites)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
LANGUAGES = [
    ("en", "English"),
    ("hi", "हिन्दी"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]

# ---------------------------------------------------------------------------
# Static + private media
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# Uploaded documents live OUTSIDE any static/public path and are streamed only
# by authorised views (customs.models.private_storage has no URL).
PRIVATE_MEDIA_ROOT = config("PRIVATE_MEDIA_ROOT", default=str(BASE_DIR / "private_media"))
MAX_UPLOAD_MB = config("MAX_UPLOAD_MB", default=10, cast=int)
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# DRF + JWT
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "customs.auth.AuditJWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_FILTER_BACKENDS": ("django_filters.rest_framework.DjangoFilterBackend",),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "EXCEPTION_HANDLER": "customs.api_exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": config("API_THROTTLE_ANON", default="60/min"),
        "user": config("API_THROTTLE_USER", default="600/min"),
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=config("ACCESS_TOKEN_LIFETIME_MIN", default=60, cast=int)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=config("REFRESH_TOKEN_LIFETIME_DAYS", default=7, cast=int)),
}

# CORS is closed unless origins are listed explicitly. Never wildcard.
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = config("CORS_ALLOWED_ORIGINS", default="", cast=Csv())
CORS_ALLOW_CREDENTIALS = True

# ---------------------------------------------------------------------------
# Cache (login lockout counters) and Celery (async ML inference)
# ---------------------------------------------------------------------------
REDIS_URL = config("REDIS_URL", default="")
_USE_REDIS = bool(REDIS_URL) and not REDIS_URL.startswith("memory")
if _USE_REDIS:
    CACHES = {"default": {"BACKEND": "django_redis.cache.RedisCache", "LOCATION": REDIS_URL}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

CELERY_BROKER_URL = REDIS_URL if _USE_REDIS else "memory://"
CELERY_RESULT_BACKEND = REDIS_URL if _USE_REDIS else "cache+memory://"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_BROKER_CONNECTION_TIMEOUT = 2
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 2, "socket_timeout": 2, "max_retries": 1}
CELERY_TASK_PUBLISH_RETRY = False
from celery.schedules import crontab  # noqa: E402

CELERY_BEAT_SCHEDULE = {
    "notify-overdue-reviews": {"task": "customs.notify_overdue_reviews", "schedule": crontab(hour=8, minute=0)},
    "refresh-analytics-views": {"task": "customs.refresh_materialized_views", "schedule": crontab(minute="*/10")},
    "prepare-auditlog-partitions": {"task": "customs.ensure_auditlog_partitions", "schedule": crontab(day_of_month=1, hour=2, minute=0)},
    "retrain-live-models-daily": {"task": "customs.retrain_live_models", "schedule": crontab(hour=2, minute=30), "kwargs": {"trigger": "SCHEDULED", "debounce": False}},
}
CELERY_TASK_ALWAYS_EAGER = config("CELERY_TASK_ALWAYS_EAGER", default=False, cast=bool)

# ---------------------------------------------------------------------------
# Project-specific config (overridable at runtime by validated SystemSetting rows)
# ---------------------------------------------------------------------------
RISK_SCORE_INSPECTION_THRESHOLD = config("RISK_SCORE_INSPECTION_THRESHOLD", default=0.85, cast=float)
ASSESSMENT_SLA_DAYS = config("ASSESSMENT_SLA_DAYS", default=3, cast=int)
# Trade-partner countries accepted on filings (origin for imports, destination for exports).
ALLOWED_TRADE_COUNTRIES = config("ALLOWED_TRADE_COUNTRIES", default="Japan,USA,South Korea", cast=Csv())
# Serve the analytics API from pre-aggregated materialized views (stale by up to the refresh interval).
ANALYTICS_USE_MATERIALIZED_VIEWS = config("ANALYTICS_USE_MATERIALIZED_VIEWS", default=True, cast=bool)
HS_SUGGESTION_MIN_CONFIDENCE = config("HS_SUGGESTION_MIN_CONFIDENCE", default=0.30, cast=float)
ML_ARTIFACTS_DIR = config("ML_ARTIFACTS_DIR", default=str(BASE_DIR / "customs" / "ml" / "artifacts"))
ML_AUTO_RETRAIN_ON_OUTCOME = config("ML_AUTO_RETRAIN_ON_OUTCOME", default=True, cast=bool)
ML_AUTO_RETRAIN_ON_INPUT = config("ML_AUTO_RETRAIN_ON_INPUT", default=True, cast=bool)
ML_RETRAIN_DEBOUNCE_SECONDS = config("ML_RETRAIN_DEBOUNCE_SECONDS", default=30, cast=int)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "customs.ml": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "customs.signals": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "customs.workflow": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

UNFOLD = {
    "SITE_TITLE": "Customs Clearance Engine",
    "SITE_HEADER": "Customs Portal",
    "SITE_SUBHEADER": "AI-Powered Risk & Tariff Processing",
    "SHOW_HISTORY": True,
    "COLORS": {
        "primary": {
            "50": "238 242 255",
            "100": "224 231 255",
            "200": "199 210 254",
            "300": "165 180 252",
            "400": "129 140 248",
            "500": "99 102 241",
            "600": "79 70 229",
            "700": "67 56 202",
            "800": "55 48 163",
            "900": "49 46 129",
            "950": "30 27 75",
        },
    },
}
