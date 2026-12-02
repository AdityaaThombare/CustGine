FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# pg_dump refuses to dump a server NEWER than itself, so the client must match the postgres:16 service
# (Debian's own postgresql-client is another major version): take it from the PostgreSQL apt repository.
RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl ca-certificates gnupg \
    && install -d /usr/share/keyrings \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor -o /usr/share/keyrings/pgdg.gpg \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/keyrings/pgdg.gpg] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends libpq-dev postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# private (non-public) document storage + artifact dir; run as an unprivileged user
RUN mkdir -p /app/customs/ml/artifacts /app/private_media /app/staticfiles /app/backups \
    && chmod +x /app/deploy/entrypoint.sh \
    && useradd --create-home --uid 10001 app && chown -R app:app /app/private_media /app/staticfiles /app/backups /app/customs/ml/artifacts
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status==200 else 1)"

ENTRYPOINT ["/app/deploy/entrypoint.sh"]
CMD ["web"]
