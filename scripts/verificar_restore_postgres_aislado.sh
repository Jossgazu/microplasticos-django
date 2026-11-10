#!/bin/sh
# Prueba real de restauración en contenedor EFÍMERO SIN RED y sin puertos.
# USO: sh scripts/verificar_restore_postgres_aislado.sh /ruta/postgres_UTC.dump /ruta/media_UTC.tar
set -eu

if [ "$#" -ne 2 ] || [ ! -s "$1" ] || [ ! -s "$2" ]; then
    printf 'Uso: sh %s /ruta/postgres.dump /ruta/media.tar\n' "$0" >&2
    exit 2
fi

db=$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")
media=$(cd "$(dirname "$2")" && pwd -P)/$(basename "$2")
container="pfc-pg-restore-$(date -u +%s)-$$"
# Usuario/BD y clave ÚNICAMENTE del contenedor de prueba; sin red.
password=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')

cleanup() { docker rm -f "$container" > /dev/null 2>&1 || true; }
trap cleanup EXIT HUP INT TERM

tar -tf "$media" > /dev/null
printf 'Archivo media.tar legible: OK.\n'

docker run -d --rm --name "$container" --network none \
    -e POSTGRES_DB=qa_restore -e POSTGRES_USER=qa_restore \
    -e "POSTGRES_PASSWORD=$password" postgres:16-alpine > /dev/null

ready=0
i=0
while [ "$i" -lt 45 ]; do
    # La imagen oficial abre primero un PostgreSQL TEMPORAL para inicializar
    # y luego lo apaga. No confundir esa ventana con el servidor definitivo.
    if docker logs "$container" 2>&1 | grep -q 'PostgreSQL init process complete'; then
      if docker exec "$container" pg_isready -U qa_restore -d qa_restore > /dev/null 2>&1; then
        ready=1
        break
      fi
    fi
    i=$((i + 1))
    sleep 1
done
if [ "$ready" -ne 1 ]; then
    printf 'ERROR: PostgreSQL de restauración no inició.\n' >&2
    exit 1
fi

printf 'Restaurando EXCLUSIVAMENTE en %s (sin red ni puertos)...\n' "$container"
docker exec -i "$container" pg_restore -U qa_restore -d qa_restore \
    --no-owner --no-acl --exit-on-error --single-transaction < "$db"

# Un conteo simple y verificable prueba que el esquema del proyecto se restauró.
docker exec "$container" psql -X -A -t -U qa_restore -d qa_restore \
    -c 'SELECT COUNT(*) FROM django_migrations;' > /dev/null
printf 'APROBADO: base restaurada, tabla django_migrations consultable, media.tar legible.\n'
printf 'El contenedor efímero se elimina automáticamente. No se alteró producción.\n'
