"""
Development / demo / test settings.

Relaxes only what a laptop needs: DEBUG on, a clearly-fake secret key, no HTTPS
redirect, console e-mail (password-reset links are printed to the terminal),
and eager Celery so scoring runs inline without Redis. NEVER use in production.
"""
import os
import sys

os.environ["DEBUG"] = "True"
os.environ.setdefault("SECRET_KEY", "dev-only-insecure-key-do-not-use-in-production-000000")
os.environ.setdefault("SECURE_SSL_REDIRECT", "False")
os.environ.setdefault("CELERY_TASK_ALWAYS_EAGER", "True")

from .settings import *  # noqa: E402,F401,F403

DEBUG = True
ALLOWED_HOSTS = ["*"]
SECURE_SSL_REDIRECT = False
SECURE_PROXY_SSL_HEADER = None
SECURE_HSTS_SECONDS = 0
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
CORS_ALLOWED_ORIGINS = ["http://localhost:5173", "http://localhost", "http://127.0.0.1"]
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = False

if "test" in sys.argv:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    PRIVATE_MEDIA_ROOT = str(BASE_DIR / "private_media_test")  # noqa: F405
    REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_CLASSES": ()}  # noqa: F405
    TEST_RUNNER = "customs.testing.CleanMediaRunner"
    ML_AUTO_RETRAIN_ON_OUTCOME = False
    ML_AUTO_RETRAIN_ON_INPUT = False
