#!/bin/sh
# Prueba local sin credenciales productivas; crea y destruye dos PG efímeros.
set -eu
project=$(cd "$(dirname "$0")/../../../" && pwd -P)
work=$(mktemp -d)
source="pfc-pg-origen-$(date -u +%s)-$$"
cleanup() {
    docker rm -f "$source" > /dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT HUP INT TERM

docker run -d --rm --name "$source" --network none \
    -e POSTGRES_DB=qa_source -e POSTGRES_USER=qa_source \
    -e POSTGRES_PASSWORD=QA_TEMPORAL_SOLO_SIN_RED postgres:16-alpine > /dev/null

ready=0
i=0
while [ "$i" -lt 40 ]; do
    if docker exec "$source" pg_isready -U qa_source -d qa_source > /dev/null 2>&1; then
        ready=1
        break
    fi
    i=$((i + 1))
    sleep 1
done
test "$ready" -eq 1

docker exec "$source" psql -X -v ON_ERROR_STOP=1 -U qa_source -d qa_source \
    -c 'CREATE TABLE django_migrations (id integer PRIMARY KEY); INSERT INTO django_migrations (id) VALUES (1);' > /dev/null

docker exec "$source" pg_dump -U qa_source -d qa_source -Fc > "$work/prueba.dump"
printf '%s\n' 'media sintética sin datos reales' > "$work/media.txt"
tar -cf "$work/media.tar" -C "$work" media.txt

sh "$project/scripts/verificar_restore_postgres_aislado.sh" "$work/prueba.dump" "$work/media.tar"
