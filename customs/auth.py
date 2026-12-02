"""DRF authentication that also tells PostgreSQL who the actor is.

AuditUserMiddleware runs before DRF authenticates a JWT, so for API calls it
sees an anonymous user. This subclass sets `app.current_user` for the
current transaction (and the row-level-security context) once the token has been verified, so the DB audit
triggers record the real username for API writes too.
"""
from django.db import connection

from customs.db import set_rls_context
from rest_framework_simplejwt.authentication import JWTAuthentication


class AuditJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None and connection.vendor == "postgresql" and connection.in_atomic_block:
            user = result[0]
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('app.current_user', %s, true);", [user.username])
            set_rls_context(user)
        return result
