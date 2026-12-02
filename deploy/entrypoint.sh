#!/bin/sh
# Container entrypoint for the web service. Only the web container migrates;
# workers just wait for the schema. Migrations are NEVER auto-generated here.
set -e

if [ "$1" = "web" ]; then
  echo "[entrypoint] waiting for database..."
  python - <<'PY'
import os, sys, time, psycopg2
for _ in range(60):
    try:
        psycopg2.connect(dbname=os.environ["POSTGRES_DB"], user=os.environ["POSTGRES_USER"],
                         password=os.environ["POSTGRES_PASSWORD"], host=os.environ.get("POSTGRES_HOST", "db"),
                         port=os.environ.get("POSTGRES_PORT", "5432")).close()
        sys.exit(0)
    except Exception:
        time.sleep(1)
sys.exit("database not reachable")
PY
  echo "[entrypoint] applying migrations (includes the PL/pgSQL workflow rules)"
  python manage.py migrate --noinput
  python manage.py install_db_rules --check
  python manage.py auditlog_partitions --ahead 3 >/dev/null
  python manage.py install_rls --check >/dev/null
  python manage.py collectstatic --noinput >/dev/null
  python manage.py ml_check_artifacts || echo "[entrypoint] WARNING: ML artifacts unusable - documented fallbacks are active until you run 'manage.py ml_train'."
  shift
  exec gunicorn customs_project.wsgi:application --bind 0.0.0.0:8000 --workers "${WEB_CONCURRENCY:-3}" --access-logfile - "$@"
fi

exec "$@"
