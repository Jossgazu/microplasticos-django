#!/bin/sh
# Copia verificable de PostgreSQL y MEDIA_ROOT. No detiene ni modifica servicios.
# USO VPS: sh scripts/backup_postgres_dokploy.sh /ruta/docker-compose.yml /ruta/privada/backups
set -eu

if [ "$#" -ne 2 ] || [ ! -f "$1" ]; then
    printf 'Uso: sh %s /ruta/docker-compose.yml /ruta/privada/backups\n' "$0" >&2
    exit 2
fi

compose_file=$1
backup_dir=$2
umask 077
mkdir -p "$backup_dir"
backup_dir=$(cd "$backup_dir" && pwd -P)
case "$backup_dir" in
    /|/tmp|/var/tmp) printf 'Rechazado: directorio de respaldo demasiado amplio.\n' >&2; exit 2 ;;
esac
chmod 700 "$backup_dir"

compose_dir=$(cd "$(dirname "$compose_file")" && pwd -P)
compose_name=$(basename "$compose_file")
cd "$compose_dir"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
db="$backup_dir/postgres_$stamp.dump"
media="$backup_dir/media_$stamp.tar"
manifest="$backup_dir/sha256_$stamp.txt"
cleanup() { rm -f "$db.tmp" "$media.tmp"; }
trap cleanup EXIT HUP INT TERM

printf 'Creando respaldo PostgreSQL (%s UTC).\n' "$stamp"
docker compose -f "$compose_name" exec -T database sh -c \
    'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_dump -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-acl' \
    > "$db.tmp"
test -s "$db.tmp"

# pg_restore -l analiza la estructura del archivo; no modifica la BD.
docker compose -f "$compose_name" exec -T database pg_restore -l < "$db.tmp" > /dev/null
mv "$db.tmp" "$db"

printf 'Creando respaldo de imágenes y checkpoints de /app/media.\n'
docker compose -f "$compose_name" exec -T backend sh -c \
    'cd /app/media && exec tar -cf - .' > "$media.tmp"
test -s "$media.tmp"
tar -tf "$media.tmp" > /dev/null
mv "$media.tmp" "$media"

(
    cd "$backup_dir"
    sha256sum "$(basename "$db")" "$(basename "$media")" > "$(basename "$manifest")"
)
printf 'OK: respaldo PostgreSQL, media y SHA-256:\n%s\n%s\n%s\n' "$db" "$media" "$manifest"
printf 'AVISO: guarde una copia CIFRADA fuera del VPS. No restaurar sobre producción.\n'
