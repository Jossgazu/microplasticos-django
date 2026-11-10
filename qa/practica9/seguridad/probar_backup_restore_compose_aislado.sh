#!/bin/sh
# Ensayo no destructivo del par backup/restore con Compose y datos sintéticos.
set -eu
repo=$(cd "$(dirname "$0")/../../../" && pwd -P)
work=$(mktemp -d)
name="pfcbackupqa$(date -u +%s)$$"

cleanup() {
    docker compose -p "$name" -f "$work/docker-compose.yaml" down -v > /dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT HUP INT TERM

cat > "$work/docker-compose.yaml" <<'YAML'
services:
  database:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: qatest
      POSTGRES_DB: qatest
      POSTGRES_PASSWORD: QA_NO_PRODUCTIVO
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U qatest -d qatest"]
      interval: 1s
      timeout: 1s
      retries: 30
  backend:
    image: alpine:3.20
    command: ["sh", "-c", "mkdir -p /app/media && echo QA > /app/media/imagen_sintetica.txt && sleep 240"]
    depends_on:
      database:
        condition: service_healthy
YAML

docker compose -p "$name" -f "$work/docker-compose.yaml" up -d > /dev/null
docker compose -p "$name" -f "$work/docker-compose.yaml" exec -T database \
    psql -X -v ON_ERROR_STOP=1 -U qatest -d qatest \
    -c 'CREATE TABLE django_migrations (id integer PRIMARY KEY); INSERT INTO django_migrations VALUES (42);' > /dev/null

# El script productivo acepta el fichero Compose real; aquí se prueba un sustituto.
# El nombre de proyecto se comunica mediante COMPOSE_PROJECT_NAME en esta llamada.
COMPOSE_PROJECT_NAME="$name" sh "$repo/scripts/backup_postgres_dokploy.sh" \
    "$work/docker-compose.yaml" "$work/backups"

db=$(find "$work/backups" -maxdepth 1 -name 'postgres_*.dump' -print -quit)
media=$(find "$work/backups" -maxdepth 1 -name 'media_*.tar' -print -quit)
test -n "$db" && test -n "$media"
sh "$repo/scripts/verificar_restore_postgres_aislado.sh" "$db" "$media"
printf 'APROBADO: exportación Compose + restauración PostgreSQL sin tocar producción.\n'
