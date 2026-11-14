#!/usr/bin/env bash
# CP-25 | Restauración funcional AISLADA. No ejecuta migrate, Celery ni cambia producción.
# Uso: bash scripts/cp25_restore_django_integral_aislado.sh DUMP MEDIA_TAR COMPOSE [USUARIO_QA=14] [DATASET_QA=807] [ANALISIS_QA=192]
set -Eeuo pipefail
umask 077

[[ $# -ge 3 && $# -le 6 ]] || { echo "USO: bash $0 DUMP MEDIA_TAR COMPOSE [QA_USER_ID] [QA_DATASET_ID] [QA_ANALISIS_ID]" >&2; exit 2; }
DB_BACKUP=$(realpath -- "$1")
MEDIA_BACKUP=$(realpath -- "$2")
COMPOSE_FILE=$(realpath -- "$3")
QA_USER=${4:-14}
QA_DATASET=${5:-807}
QA_ANALISIS=${6:-192}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
CHECKER="$SCRIPT_DIR/validar_django_restaurado.py"
[[ -f "$DB_BACKUP" && -s "$DB_BACKUP" && -f "$MEDIA_BACKUP" && -s "$MEDIA_BACKUP" && -f "$COMPOSE_FILE" && -f "$CHECKER" ]] || { echo "ERROR: falta un respaldo, Compose o validador" >&2; exit 2; }
[[ "$QA_USER" =~ ^[0-9]+$ && "$QA_DATASET" =~ ^[0-9]+$ && "$QA_ANALISIS" =~ ^[0-9]+$ ]] || { echo "ERROR: IDs QA inválidos" >&2; exit 2; }
[[ $(id -u) == 0 ]] || { echo "ERROR: ejecutar como root" >&2; exit 2; }
for cmd in docker python3 tar sha256sum realpath; do command -v "$cmd" >/dev/null || { echo "ERROR: falta $cmd" >&2; exit 2; }; done
docker info >/dev/null 2>&1 || { echo "ERROR: Docker no disponible" >&2; exit 2; }

DUMP_NAME=$(basename -- "$DB_BACKUP")
[[ "$DUMP_NAME" =~ ^postgres_([0-9]{8}T[0-9]{6}Z)\.dump$ ]] || { echo "ERROR: nombre del dump no esperado" >&2; exit 2; }
STAMP=${BASH_REMATCH[1]}
[[ $(basename -- "$MEDIA_BACKUP") == "media_$STAMP.tar" ]] || { echo "ERROR: respaldos de fechas distintas" >&2; exit 2; }
BASE=$(dirname -- "$DB_BACKUP")
RUN_ID="pfc-cp25-$(date -u +%s)-$$"
WORK="$BASE/${RUN_ID}_temporal"
EVID="$BASE/${RUN_ID}_evidencias"
NET="$RUN_ID-net"
PG="$RUN_ID-db"
RD="$RUN_ID-redis"
DJ="$RUN_ID-web"
NX="$RUN_ID-nginx"
mkdir -m 700 -- "$EVID" "$WORK"
mkdir -m 700 -- "$WORK/media"
LOG="$EVID/log_sin_secretos.txt"
START=$(date +%s)
STEP="inicio"
NET_CREATED=0

log() { printf "[%s] CP-25: %s\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" | tee -a "$LOG"; }
cleanup() {
  code=$?
  trap - EXIT INT TERM HUP
  set +e
  if (( code )); then log "INCOMPLETO: etapa=$STEP, código=$code"; fi
  for name in "$NX" "$DJ" "$RD" "$PG"; do docker rm -f -v "$name" >/dev/null 2>&1 || true; done
  if (( NET_CREATED )); then docker network rm "$NET" >/dev/null 2>&1 || true; fi
  if [[ -d "$WORK" && "$WORK" == "$BASE/${RUN_ID}_temporal" ]]; then rm -rf -- "$WORK"; fi
  log "Duración hasta limpieza: $(( $(date +%s) - START )) segundos; exit=$code"
  log "Registros sin secretos: $EVID"
  exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

log "Inicio; no se modifican servicios ni volúmenes de producción."
STEP=integridad
MANIFEST="$BASE/sha256_$STAMP.txt"
if [[ -f "$MANIFEST" ]]; then (cd "$BASE" && sha256sum -c -- "$(basename "$MANIFEST")") | tee -a "$LOG"; else log "AVISO: sin manifest SHA-256"; fi

STEP=recursos
FREE_MEM=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
[[ "$FREE_MEM" =~ ^[0-9]+$ ]] && (( FREE_MEM >= 2097152 )) || { log "ERROR: exige al menos 2 GiB RAM disponible"; exit 8; }
SPACE_KB=$(df -Pk "$WORK" | awk 'NR==2 {print $4}')
TAR_KB=$(du -k "$MEDIA_BACKUP" | awk '{print $1}')
(( SPACE_KB > TAR_KB + 2097152 )) || { log "ERROR: espacio libre insuficiente"; exit 8; }
log "RAM libre: $(( FREE_MEM / 1024 )) MiB; disco suficiente."

STEP=imagenes
COMPOSE_DIR=$(dirname -- "$COMPOSE_FILE")
COMPOSE_NAME=$(basename -- "$COMPOSE_FILE")
service_id() { (cd "$COMPOSE_DIR" && docker compose -f "$COMPOSE_NAME" ps -q "$1"); }
PID_BACKEND=$(service_id backend)
PID_DB=$(service_id database)
PID_NGINX=$(service_id nginx)
PID_REDIS=$(service_id redis)
[[ -n "$PID_BACKEND" && -n "$PID_DB" && -n "$PID_NGINX" && -n "$PID_REDIS" ]] || { log "ERROR: faltan servicios productivos activos"; exit 3; }
IMAGE_WEB=$(docker inspect -f '{{.Image}}' "$PID_BACKEND")
IMAGE_DB=$(docker inspect -f '{{.Image}}' "$PID_DB")
IMAGE_NGINX=$(docker inspect -f '{{.Image}}' "$PID_NGINX")
IMAGE_REDIS=$(docker inspect -f '{{.Image}}' "$PID_REDIS")
for image in "$IMAGE_WEB" "$IMAGE_DB" "$IMAGE_NGINX" "$IMAGE_REDIS"; do docker image inspect "$image" >/dev/null; done
log "Identificadas cuatro imágenes Docker locales; no se descargará nada."

STEP=archivos
python3 - "$MEDIA_BACKUP" <<'PY'
import pathlib,sys,tarfile
with tarfile.open(sys.argv[1],"r:") as tar:
    count=0
    for item in tar:
        path=pathlib.PurePosixPath(item.name)
        if item.name.startswith("/") or ".." in path.parts or item.issym() or item.islnk() or item.isdev():
            raise SystemExit("TAR contiene entradas peligrosas: abortado")
        count+=1
print("TAR: comprobadas",count,"entradas")
PY
log "Extrayendo el TAR en una carpeta privada temporal, sin modificar /app/media."
EXTRACT_START=$(date +%s)
tar --no-same-owner --no-same-permissions -xf "$MEDIA_BACKUP" -C "$WORK/media"
chmod -R a+rX "$WORK/media"
log "Multimedia restaurada en $(( $(date +%s) - EXTRACT_START )) s; archivos: $(find "$WORK/media" -type f | wc -l)"
docker cp "$PID_NGINX:/etc/nginx/conf.d/default.conf" "$WORK/nginx.conf"
grep -Fq "backend:8000" "$WORK/nginx.conf" && grep -Fq "/_private_media/" "$WORK/nginx.conf" || { log "ERROR: nginx.conf no coincide con la arquitectura prevista"; exit 5; }

STEP=red_aislada
docker network create --internal "$NET" >/dev/null
NET_CREATED=1
PW=$(od -An -N18 -tx1 /dev/urandom | tr -d ' \n')
SECRET=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')

STEP=postgres
docker run -d --rm --name "$PG" --network "$NET" --network-alias database --memory=768m --cpus=1 \
  --tmpfs /var/lib/postgresql/data:rw,nosuid,nodev,size=536870912 \
  -e POSTGRES_DB=qa_restore -e POSTGRES_USER=qa_restore -e "POSTGRES_PASSWORD=$PW" "$IMAGE_DB" >/dev/null
READY=0
for _ in $(seq 1 75); do
  if docker logs "$PG" 2>&1 | grep -q "PostgreSQL init process complete" && \
    docker exec "$PG" pg_isready -U qa_restore -d qa_restore >/dev/null 2>&1; then READY=1; break; fi
  sleep 1
done
(( READY )) || { log "ERROR: PostgreSQL aislado no inicia"; exit 6; }

STEP=pg_restore
log "Restaurando exclusivamente en PostgreSQL temporal."
REST_START=$(date +%s)
docker exec -i "$PG" pg_restore -U qa_restore -d qa_restore --no-owner --no-acl --exit-on-error --single-transaction < "$DB_BACKUP"
log "pg_restore terminado en $(( $(date +%s) - REST_START )) s."

STEP=redis
docker run -d --rm --name "$RD" --network "$NET" --network-alias redis \
  --memory=128m --cpus=0.5 "$IMAGE_REDIS" redis-server --save "" --appendonly no --maxmemory 64mb >/dev/null

STEP=django
log "Iniciando Django desde imagen instalada; NO migrate, NO Celery, NO collectstatic."
docker run -d --rm --name "$DJ" --network "$NET" --network-alias backend --memory=1g --cpus=1 \
  --mount "type=bind,src=$WORK/media,dst=/app/media,readonly" \
  -e DATABASE_NAME=qa_restore -e DATABASE_USER=qa_restore -e "DATABASE_PASSWORD=$PW" \
  -e DATABASE_HOST=database -e DATABASE_PORT=5432 -e "SECRET_KEY=$SECRET" \
  -e DEBUG=False -e ALLOWED_HOSTS=localhost,127.0.0.1 \
  -e CELERY_BROKER_URL=redis://redis:6379/0 -e CELERY_RESULT_BACKEND=redis://redis:6379/1 \
  -e REDIS_CACHE_URL=redis://redis:6379/2 -e ANALISIS_ASINCRONO=True \
  -e CP25_QA_USER_ID="$QA_USER" -e CP25_QA_DATASET_ID="$QA_DATASET" -e CP25_QA_ANALISIS_ID="$QA_ANALISIS" \
  "$IMAGE_WEB" /app/.venv/bin/gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 90 --access-logfile /dev/null >/dev/null

STEP=nginx
docker run -d --rm --name "$NX" --network "$NET" --network-alias nginx --memory=128m --cpus=0.5 \
  --mount "type=bind,src=$WORK/nginx.conf,dst=/etc/nginx/conf.d/default.conf,readonly" \
  --mount "type=bind,src=$WORK/media,dst=/var/www/media,readonly" "$IMAGE_NGINX" >/dev/null

STEP=salud
log "Comprobando /healthz/ a través de Nginx aislado."
READY=0
for _ in $(seq 1 60); do
  if docker exec "$DJ" /app/.venv/bin/python -c \
    'import urllib.request; req=urllib.request.Request("http://nginx/healthz/",headers={"Host":"localhost"}); assert urllib.request.urlopen(req,timeout=3).status==200' \
    >/dev/null 2>&1; then READY=1; break; fi
  sleep 1
done
(( READY )) || { log "ERROR: Nginx/Django no alcanzaron estado saludable"; exit 7; }

STEP=validacion
log "Probando API, PDF, JWT temporal y multimedia privada en la réplica."
docker exec -i "$DJ" /app/.venv/bin/python - < "$CHECKER" | tee "$EVID/respuestas_sanitizadas.jsonl"
STEP=terminado
log "APROBADO: recuperación funcional aislada en $(( $(date +%s) - START )) s (NO es RTO de failover).";
