#!/bin/sh
# DeFi Tome test site for Linux and macOS. Guide: .github/docs/TEST_SITE.md
set -eu
cd "$(dirname "$0")"
compose() { docker compose -f deploy/compose.yaml "$@"; }

if ! docker info >/dev/null 2>&1; then
    echo "Docker is not running, or this account may not use it. Start Docker and try again."
    exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
    echo "Docker Compose is missing. Install the docker-compose-plugin (or docker-compose-v2) package and try again."
    exit 1
fi
if [ ! -f deploy/.env ] && docker volume inspect defitome_site-data >/dev/null 2>&1; then
    echo "This computer already has a test site, but deploy/.env is missing here."
    echo "Copy deploy/.env from the old folder or your safe copy; new keys cannot open its wallets."
    exit 1
fi
if [ ! -f deploy/.env ] || [ ! -d deploy/backups ]; then
    docker run --rm -v "$PWD/deploy:/deploy" python:3.12-slim-bookworm python /deploy/setup.py
fi

case "${1:-start}" in
    start)
        compose up -d --build --remove-orphans
        echo "DeFi Tome is starting at http://localhost:8000" ;;
    stop) compose --profile "*" down ;;
    status) compose exec site python manage.py site_status ;;
    admin) compose exec site python manage.py createsuperuser ;;
    backup) compose exec jobs python /app/deploy/jobs.py backup ;;
    logs) shift; compose logs --tail 100 -f "$@" ;;
    node) shift; compose exec node evrmore-cli -datadir=/data "$@" ;;
    *) echo "Use: ./test-site.sh [start|stop|status|admin|backup|logs|node]"; exit 1 ;;
esac
