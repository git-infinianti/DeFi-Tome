# The DeFi Tome site. deploy/compose.yaml runs it together with its node, IPFS and jobs.
FROM python:3.12-bookworm AS build
COPY requirements.txt /tmp/
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM python:3.12-slim-bookworm
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    DJANGO_STATIC_ROOT=/app/staticfiles \
    DJANGO_DATABASE_PATH=/data/db.sqlite3 \
    EVRMORE_AUTH_DATABASE_PATH=/data/evrmore_auth.sqlite3
COPY --from=build /venv /venv
COPY Tome /app/Tome
COPY deploy /app/deploy
WORKDIR /app/Tome
# Debug only skips the secrets here; nothing from this step but the CSS is kept.
RUN DJANGO_DEBUG=True python manage.py collectstatic --noinput \
    && useradd --uid 1000 tome && mkdir /data /backups && chown tome /data /backups
USER tome
EXPOSE 8000
# One process, because the cache lives in its memory.
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py bootstrap_access_scaffold && exec gunicorn Tome.wsgi --bind 0.0.0.0:8000 --workers 1 --threads 8 --timeout 120 --no-control-socket"]
