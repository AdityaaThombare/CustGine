from django.db import connection


def set_db_actor(username=None):
    """Sets PostgreSQL transaction-local setting `app.current_user` to the given
    username, defaulting to 'system:celery' when no user is specified.
    Used by Celery tasks or background scripts before writing to the database.
    """
    actor = username if username else "system:celery"
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            is_local = connection.in_atomic_block
            cursor.execute("SELECT set_config('app.current_user', %s, %s);", [actor, is_local])
    return actor


def set_rls_context(user):
    """Tells PostgreSQL who is acting so the row-level-security policy on
    customs_shipment can filter rows (see sql/row_level_security.sql).

    Transaction-local when inside a transaction; otherwise session-level, so the
    caller must clear it with `clear_rls_context()` when the request ends."""
    if connection.vendor != "postgresql":
        return
    if user is not None and user.is_authenticated and user.is_active:
        role, uid, org = user.effective_role, user.pk, user.organization_id
    else:
        role, uid, org = "ANONYMOUS", None, None
    local = connection.in_atomic_block
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('app.rls_role', %s, %s), set_config('app.rls_user_id', %s, %s), "
            "set_config('app.rls_org_id', %s, %s)",
            [role, local, "" if uid is None else str(uid), local, "" if org is None else str(org), local])


def clear_rls_context():
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.rls_role', '', false), set_config('app.rls_user_id', '', false), "
                           "set_config('app.rls_org_id', '', false)")
