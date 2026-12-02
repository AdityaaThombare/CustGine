from django.db import connection, transaction

from customs.db import set_rls_context


class AuditUserMiddleware:
    """Sets the PostgreSQL session local setting `app.current_user` to the
    currently authenticated user's username (or 'anonymous') within a transaction.
    This enables database-level triggers to populate `changed_by` in `customs_auditlog`
    without requiring application-level audit boilerplate. It also publishes the
    user's role/id/organization for the row-level-security policy.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        username = (
            request.user.username
            if hasattr(request, "user") and request.user.is_authenticated
            else "anonymous"
        )

        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('app.current_user', %s, true);", [username])
                set_rls_context(getattr(request, "user", None))
            response = self.get_response(request)

        return response
