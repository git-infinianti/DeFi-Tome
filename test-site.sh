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

# The bot comes after the site, and nothing that goes wrong with it stops the site.
start_bot() {
    if ! grep -q '^DISCORD_BOT_TOKEN=.*[A-Za-z0-9]' deploy/.env; then
        compose rm -sf bot >/dev/null 2>&1 || true
        return 0
    fi
    echo "Getting the newest Discord bot from GitHub..."
    compose build bot || echo "The Discord bot could not be updated. Using the copy from last time, if there is one."
    if compose up -d --no-build --pull never bot; then
        echo "The Discord bot is starting. To follow it: ./test-site.sh logs bot"
    else
        echo "The Discord bot did not start. The site runs without it."
    fi
}

case "${1:-start}" in
    start)
        compose up -d --build --remove-orphans
        echo "DeFi Tome is starting at http://localhost:8000"
        start_bot ;;
    stop) compose --profile "*" down ;;
    status) compose exec site python manage.py site_status ;;
    admin) compose exec site python manage.py createsuperuser ;;
    backup) compose exec jobs python /app/deploy/jobs.py backup ;;
    logs) shift; compose logs --tail 100 -f "$@" ;;
    node) shift; compose exec node evrmore-cli -datadir=/data "$@" ;;
    *) echo "Use: ./test-site.sh [start|stop|status|admin|backup|logs|node]"; exit 1 ;;
esac
