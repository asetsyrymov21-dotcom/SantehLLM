#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/santeh}"
BRANCH="${BRANCH:-main}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.vps.yml}"
BACKUP_DIR="${BACKUP_DIR:-$APP_DIR/backups/postgres}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"

cd "$APP_DIR"

echo "Deploying Santeh from branch: $BRANCH"

git fetch origin "$BRANCH"
git reset --hard "origin/$BRANCH"

if [ ! -f ".env" ]; then
  echo "ERROR: .env is missing on VPS at $APP_DIR/.env"
  echo "Create .env locally on this VPS with the required production secrets; never commit it."
  exit 1
fi

docker compose -f "$COMPOSE_FILE" up -d db
docker compose -f "$COMPOSE_FILE" exec -T db sh -c \
  'until pg_isready -U "${POSTGRES_USER:-postgres}" >/dev/null 2>&1; do sleep 1; done'
docker compose -f "$COMPOSE_FILE" exec -T db sh -c \
  'createdb -U "${POSTGRES_USER:-postgres}" "${POSTGRES_DB:-santeh}" 2>/dev/null || true'

mkdir -p "$BACKUP_DIR"
# Dumps hold the whole database: only the deploy user may read them.
chmod 700 "$BACKUP_DIR"
BACKUP_FILE="$BACKUP_DIR/santeh-postgres-$(date -u +%Y%m%dT%H%M%SZ).dump"
echo "Creating PostgreSQL backup: $BACKUP_FILE"
(
  umask 077
  docker compose -f "$COMPOSE_FILE" exec -T db sh -c \
    'pg_dump -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-santeh}" --format=custom' \
    > "$BACKUP_FILE"
)
chmod 600 "$BACKUP_DIR"/santeh-postgres-*.dump
find "$BACKUP_DIR" -type f -name 'santeh-postgres-*.dump' -mtime +"$BACKUP_KEEP_DAYS" -delete

docker compose -f "$COMPOSE_FILE" build
docker compose -f "$COMPOSE_FILE" run --rm migrate
docker compose -f "$COMPOSE_FILE" up -d --remove-orphans
docker compose -f "$COMPOSE_FILE" ps

echo "Deploy complete."
