#!/usr/bin/env bash
# PFC Práctica 9 / H-09-06. Solo operador root del VPS, con ventana de mantenimiento.
# Ajusta ÚNICAMENTE el servicio nginx si la regla versionada no está aplicada.
# No altera bases de datos, volúmenes de medios, backend, Redis ni Celery.
set -Eeuo pipefail
umask 077

APP="/etc/dokploy/compose/tesismicroplasticos-back-db-yxtkgc/code"
BASE="https://microplasticos.duckdns.org"
LEGACY_PATH="/media/analisis/originales/LL_C13.png"
URL="${BASE}${LEGACY_PATH}"

die() { printf 'ERROR: %s\n' "$1" >&2; exit "${2:-1}"; }
[[ "$(id -u)" == 0 ]] || die "ejecutar como root del VPS; el usuario pfcqa NO tiene permiso de Docker" 80
for tool in docker curl grep sha256sum date mktemp; do
    command -v "$tool" >/dev/null 2>&1 || die "falta el comando $tool" 80
done
cd "$APP" || die "no existe la ruta de despliegue $APP" 81
[[ -f docker/nginx.conf && -f docker-compose.yaml ]] || die "faltan archivos Nginx/Compose" 81
grep -Fq 'location ~* ^/media(?:/|$)' docker/nginx.conf || die "regla anti-media ausente en repo" 81
grep -Fq 'return 403;' docker/nginx.conf || die "bloqueo 403 ausente en repo" 81
docker compose config --quiet || die "Compose inválido" 81

CID="$(docker compose ps -q nginx)"
[[ -n "$CID" ]] || die "Nginx de este proyecto no está levantado" 81
BACKUP="/root/pfc_p9_media_fix/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 -p "$BACKUP"
docker cp "$CID:/etc/nginx/conf.d/default.conf" "$BACKUP/nginx_before.conf"
cp -p docker/nginx.conf "$BACKUP/nginx_from_repo.conf"
sha256sum docker/nginx.conf "$BACKUP/nginx_before.conf" > "$BACKUP/sha256_before.txt"
printf 'BACKUP=%s\n' "$BACKUP"

# Validación segura sin alterar el contenedor productivo.
docker run --rm --pull=never --network none \
    -v "$APP/docker/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
    nginx:1.27-alpine nginx -t || die "configuración nueva inválida" 82

http_head() {
    curl --head --silent --show-error --output /dev/null \
        --write-out '%{http_code}' --max-time 15 "$1"
}
http_get_status() {
    # /healthz/ permite GET; HEAD devuelve 405 por contrato de la vista.
    # El cuerpo JSON es pequeño y se descarta: no se descargan archivos.
    curl --request GET --silent --show-error --output /dev/null \
        --write-out '%{http_code}' --max-time 15 "$1"
}

BEFORE="$(http_head "$URL")"
printf 'LEGACY_BEFORE_HTTP=%s\n' "$BEFORE"
ACTIVE_SHA="$(docker compose exec -T nginx sha256sum /etc/nginx/conf.d/default.conf | cut -d' ' -f1)"
SOURCE_SHA="$(sha256sum docker/nginx.conf | cut -d' ' -f1)"
printf 'NGINX_CONFIG_SOURCE_SHA=%s NGINX_CONFIG_ACTIVE_SHA=%s\n' "$SOURCE_SHA" "$ACTIVE_SHA"

if [[ "$BEFORE" == 200 ]]; then
    if [[ "$SOURCE_SHA" == "$ACTIVE_SHA" ]]; then
        die "configuración ya coincide con el repo y la URL sigue pública: NO reiniciar; revisar routers Traefik duplicados/otra instancia" 83
    fi
    printf 'Recreando exclusivamente nginx para actualizar el bind mount.\n'
    docker compose up -d --no-deps --force-recreate nginx || die "no se pudo recrear nginx" 84
fi

docker compose exec -T nginx nginx -t || die "nginx -t falló tras la operación" 84
# Capturar nginx -T completo; un grep -q en una tubería con pipefail puede
# generar un SIGPIPE espurio aunque la regla sí exista.
ACTIVE_CONFIG="$(docker compose exec -T nginx nginx -T 2>&1)" \
    || die "no se pudo leer la configuración efectiva" 84
grep -Fq 'location ~* ^/media(?:/|$)' <<< "$ACTIVE_CONFIG" \
    || die "no está cargada la regla para /media/" 84

AFTER="$(http_head "$URL")"
ROOT_MEDIA="$(http_head "$BASE/media/")"
PRIVATE_PROFILE="$(http_head "$BASE/api/v1/auth/perfil/")"
HEALTH="$(http_get_status "$BASE/healthz/")"
printf 'LEGACY_AFTER_HTTP=%s MEDIA_ROOT_HTTP=%s PROFILE_ANON_HTTP=%s HEALTH_GET_HTTP=%s\n' \
    "$AFTER" "$ROOT_MEDIA" "$PRIVATE_PROFILE" "$HEALTH"
printf 'before=%s\nafter=%s\nmedia_root=%s\nprofile_anonymous=%s\nhealth=%s\n' \
    "$BEFORE" "$AFTER" "$ROOT_MEDIA" "$PRIVATE_PROFILE" "$HEALTH" > "$BACKUP/veredicto.txt"

[[ "$AFTER" == 403 || "$AFTER" == 404 || "$AFTER" == 410 ]] \
    || die "URL histórica sigue accesible; inspeccionar Traefik/servicios duplicados. NO marcar H-09-06 cerrado" 85
[[ "$PRIVATE_PROFILE" == 401 && "$HEALTH" == 200 ]] \
    || die "regresión en perfil anónimo o health; investigar antes de aprobar" 86
printf 'CIERRE PRELIMINAR: legado bloqueado y servicios saludables.\n'
printf 'H-09-06 permanece pendiente de verificar propietario/ajeno y autorización del asesor.\n'
