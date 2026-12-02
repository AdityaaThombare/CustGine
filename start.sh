#!/usr/bin/env bash
# One-command launcher (Linux / macOS / Git Bash).
#   ./start.sh            create/complete .env, build, start, wait until healthy
#   ./start.sh --demo     ...and load DEVELOPMENT demo accounts/shipments (prints the password once)
#   ./start.sh stop|logs|status|reset
# `reset` deletes the database and uploaded documents (asks first).
set -euo pipefail
cd "$(dirname "$0")"

PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Python 3 is required to create .env (only the standard library is used)."; exit 1; }
command -v docker >/dev/null || { echo "Docker is required: https://docs.docker.com/get-docker/"; exit 1; }

cmd="${1:-up}"
case "$cmd" in
  stop)   docker compose down; exit 0 ;;
  logs)   docker compose logs -f --tail=100; exit 0 ;;
  status) docker compose ps; exit 0 ;;
  reset)  read -r -p "This DELETES the database and uploaded documents. Type 'yes' to continue: " a
          [ "$a" = "yes" ] && docker compose down -v; exit 0 ;;
esac

demo=0; [ "$cmd" = "--demo" ] || [ "${2:-}" = "--demo" ] && demo=1

"$PY" scripts/init_env.py
docker compose up --build -d

env_val() { grep -E "^$1=" .env 2>/dev/null | head -1 | cut -d= -f2- | tr -d "'\"" || true; }
WEB_PORT="${WEB_PORT:-$(env_val WEB_PORT)}"; WEB_PORT="${WEB_PORT:-8000}"
HTTP_PORT="${HTTP_PORT:-$(env_val HTTP_PORT)}"; HTTP_PORT="${HTTP_PORT:-80}"

echo -n "Waiting for the app to become healthy"
for _ in $(seq 1 120); do
  if curl -fsS "http://localhost:${WEB_PORT}/healthz" >/dev/null 2>&1; then ok=1; break; fi
  echo -n "."; sleep 2
done
echo
[ "${ok:-0}" = 1 ] || { echo "The app did not become healthy. Run './start.sh logs' to see why."; exit 1; }

if [ "$demo" = 1 ]; then
  DEMO_PW="${DEMO_PASSWORD:-$("$PY" -c 'import secrets;print(secrets.token_urlsafe(14))')}"
  docker compose exec -T web sh -c "python manage.py seed_demo --password '$DEMO_PW' --reset-passwords 2>/dev/null" | tail -3
  echo
  echo "Demo password for every demo_* account (shown once, not stored): $DEMO_PW"
  echo "  e.g. demo_importer, demo_exporter, demo_officer1, demo_inspector1, demo_analyst, demo_admin"
fi

echo
echo "Ready:"
echo "  Portals + API : http://localhost:${WEB_PORT}/"
echo "  Via nginx     : http://localhost:${HTTP_PORT}/   (also serves the legacy React SPA)"
echo "  Health        : http://localhost:${WEB_PORT}/healthz"
[ "$demo" = 1 ] || echo "  No users yet? Run: ./start.sh --demo    (or create an admin: docker compose exec web python manage.py createsuperuser)"
