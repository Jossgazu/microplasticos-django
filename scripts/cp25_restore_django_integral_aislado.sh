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
CW="$RUN_ID-celery-qa"
mkdir -m 700 -- "$EVID" "$WORK"
mkdir -m 700 -- "$WORK/media"
LOG="$EVID/log_sin_secretos.txt"
START=$(date +%s)
STEP="inicio"
NET_CREATED=0
BUILD_IMAGE=""

log() { printf "[%s] CP-25: %s\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" | tee -a "$LOG"; }
cleanup() {
  code=$?
  trap - EXIT INT TERM HUP
  set +e
  if (( code )); then log "INCOMPLETO: etapa=$STEP, código=$code"; fi
  for name in "$CW" "$NX" "$DJ" "$RD" "$PG"; do docker rm -f -v "$name" >/dev/null 2>&1 || true; done
  if (( NET_CREATED )); then docker network rm "$NET" >/dev/null 2>&1 || true; fi
  if [[ -n "$BUILD_IMAGE" ]]; then docker image rm "$BUILD_IMAGE" >/dev/null 2>&1 || true; fi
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
# Docker puede conservar un contenedor en ejecución después de eliminar la
# referencia a su imagen mediante limpieza/prune. Ese SHA no es reutilizable.
# Priorizar el ID real y, si no está, la referencia original de Config.Image.
imagen_disponible() {
  local contenedor="$1" formato referencia
  for formato in '{{.Image}}' '{{.Config.Image}}'; do
    referencia=$(docker inspect --type container -f "$formato" "$contenedor") || return 1
    if [[ -n "$referencia" ]] && docker image inspect "$referencia" >/dev/null 2>&1; then
      printf '%s\n' "$referencia"
      return 0
    fi
  done
  return 1
}
PID_BACKEND=$(service_id backend)
PID_DB=$(service_id database)
PID_NGINX=$(service_id nginx)
PID_REDIS=$(service_id redis)
[[ -n "$PID_BACKEND" && -n "$PID_DB" && -n "$PID_NGINX" && -n "$PID_REDIS" ]] || { log "ERROR: faltan servicios productivos activos"; exit 3; }
IMAGE_DB=$(imagen_disponible "$PID_DB") || { log "ERROR: imagen PostgreSQL ausente; no se inicia la réplica"; exit 9; }
IMAGE_NGINX=$(imagen_disponible "$PID_NGINX") || { log "ERROR: imagen Nginx ausente; no se inicia la réplica"; exit 9; }
IMAGE_REDIS=$(imagen_disponible "$PID_REDIS") || { log "ERROR: imagen Redis ausente; no se inicia la réplica"; exit 9; }
IMAGE_WEB=""
if IMAGE_WEB=$(imagen_disponible "$PID_BACKEND"); then
  log "Imagen original del backend todavía reutilizable localmente."
else
  log "AVISO: Docker no conserva la imagen reutilizable del backend en ejecución."
  # Celery se construye con el mismo Dockerfile. Es una alternativa válida
  # SOLO si su imagen existe y los archivos fundamentales son idénticos.
  PID_WORKER=$(service_id celery_worker)
  if [[ -n "$PID_WORKER" ]] && IMAGE_WORKER=$(imagen_disponible "$PID_WORKER"); then
    misma_version=1
    for archivo in \
      /app/core/settings.py \
      /app/apps/api/views.py \
      /app/apps/api/models.py \
      /app/apps/api/services/reportes_pdf.py \
      /app/modelos/best.pt; do
      hash_backend=$(docker exec "$PID_BACKEND" sha256sum "$archivo" 2>/dev/null | awk '{print $1}') || misma_version=0
      hash_worker=$(docker exec "$PID_WORKER" sha256sum "$archivo" 2>/dev/null | awk '{print $1}') || misma_version=0
      if [[ "$misma_version" -ne 1 || -z "$hash_backend" || "$hash_backend" != "$hash_worker" ]]; then
        misma_version=0
        break
      fi
    done
    if (( misma_version )); then
      IMAGE_WEB="$IMAGE_WORKER"
      log "Se usará la imagen disponible de Celery: coinciden los cinco archivos de control."
    else
      log "La imagen Celery disponible no supera la comparación de archivos; no se reutiliza."
    fi
  fi

  if [[ -z "$IMAGE_WEB" ]]; then
    if [[ "${CP25_PERMITIR_RECONSTRUCCION:-0}" != 1 ]]; then
      log "ERROR: no hay imagen Django reutilizable. Para construir una SOLO de prueba use CP25_PERMITIR_RECONSTRUCCION=1."
      exit 9
    fi
    [[ -f "$COMPOSE_DIR/Dockerfile" && -f "$COMPOSE_DIR/.dockerignore" ]] || {
      log "ERROR: faltan Dockerfile o .dockerignore; se rechaza una reconstrucción no controlada"; exit 9;
    }
    grep -Eq '^\.env$' "$COMPOSE_DIR/.dockerignore" || {
      log "ERROR: .dockerignore no excluye .env; reconstrucción rechazada"; exit 9;
    }
    BUILD_IMAGE="$RUN_ID-web:cp25"
    log "Reconstruyendo imagen EXCLUSIVAMENTE para la réplica (no reinicia servicios productivos)."
    log "LIMITACIÓN: imagen recompilada desde el checkout actual; no equivale al hash original del backend."
    docker build --pull=false --tag "$BUILD_IMAGE" --file "$COMPOSE_DIR/Dockerfile" "$COMPOSE_DIR"
    IMAGE_WEB="$BUILD_IMAGE"
  fi
fi
log "PostgreSQL, Nginx, Redis y Django: imágenes de la réplica listas."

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
mkdir -m 700 "$WORK/redis_data"
# El directorio es efimero, bajo WORK (700). Solo la imagen Redis aislada
# necesita escritura, incluida AOF para probar persistencia tras reinicio.
chmod 0777 "$WORK/redis_data"
docker run -d --rm --name "$RD" --network "$NET" --network-alias redis \
  --memory=192m --cpus=0.5 \
  --mount "type=bind,src=$WORK/redis_data,dst=/data" \
  "$IMAGE_REDIS" redis-server --save "" --appendonly yes --appendfsync always --maxmemory 128mb >/dev/null

STEP=django
# El Dockerfile deja /app/staticfiles vacio. En produccion el CMD ejecuta
# collectstatic antes de Gunicorn; saltarlo provoca HTTP 500 en /admin/login/
# (CompressedManifestStaticFilesStorage no encuentra el manifiesto).
# Ejecutarlo solo en este contenedor efimero no toca datos ni imagen productiva.
log "Preparando staticfiles e iniciando Django en la replica; NO migrate, NO Celery."
docker run -d --rm --name "$DJ" --network "$NET" --network-alias backend --memory=1g --cpus=1 \
  --mount "type=bind,src=$WORK/media,dst=/app/media,readonly" \
  -e DATABASE_NAME=qa_restore -e DATABASE_USER=qa_restore -e "DATABASE_PASSWORD=$PW" \
  -e DATABASE_HOST=database -e DATABASE_PORT=5432 -e "SECRET_KEY=$SECRET" \
  -e DEBUG=False -e ALLOWED_HOSTS=localhost,127.0.0.1 \
  -e CELERY_BROKER_URL=redis://redis:6379/0 -e CELERY_RESULT_BACKEND=redis://redis:6379/1 \
  -e REDIS_CACHE_URL=redis://redis:6379/2 -e ANALISIS_ASINCRONO=True \
  -e CP25_ENTORNO_AISLADO=1 \
  -e CP25_QA_USER_ID="$QA_USER" -e CP25_QA_DATASET_ID="$QA_DATASET" -e CP25_QA_ANALISIS_ID="$QA_ANALISIS" \
  "$IMAGE_WEB" sh -ec \
  '/app/.venv/bin/python manage.py collectstatic --noinput --verbosity 0 && exec /app/.venv/bin/gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 90 --access-logfile /dev/null' >/dev/null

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
log "APROBADO: recuperación funcional aislada en $(( $(date +%s) - START )) s (NO es RTO de failover)."

# CP-19: stress escalonado y peak/spike sobre la MISMA replica temporal.
# Capacidad maxima 12 VU, perfiles 8s, parada al primer 5xx/timeout.
# No se accede a produccion ni se generan inferencias YOLO.
STEP=rendimiento_aislado
log "CP-19: iniciando stress y peak HTTP controlados contra Nginx aislado."
docker exec -i -e CP25_TEST_RENDIMIENTO=1 "$DJ" /app/.venv/bin/python - < "$CHECKER" |
  tee -a "$EVID/respuestas_sanitizadas.jsonl"
log "CP-19: perfiles de stress y peak terminados; no equivale a p95 30VU/10min ni a YOLO concurrente."

# CP-22: regresar la suite Django EN EL VPS, pero sin usar PostgreSQL de
# produccion ni el dump recuperado como base de tests. Ejecutar dos procesos
# efimeros separados; SQLite usa :memory: y PostgreSQL crea test_qa_restore
# exclusivamente en el contenedor PostgreSQL temporal de esta prueba.
# El volumen multimedia del test es tmpfs independiente de /app/media.
STEP=regresion_backend_sqlite_vps
[[ -d "$COMPOSE_DIR/apps" && -d "$COMPOSE_DIR/core" ]] || {
  log "CP-22: checkout de pruebas apps/core no disponible; no se toca produccion."
  exit 21
}
log "CP-22: suite Django del checkout actual en contenedor QA efimero con SQLite :memory:."
if docker run --rm --name "$RUN_ID-unit-sqlite" --network "$NET" \
    --memory=1536m --cpus=1.5 \
    --mount "type=bind,src=$COMPOSE_DIR/apps,dst=/app/apps,readonly" \
    --mount "type=bind,src=$COMPOSE_DIR/core,dst=/app/core,readonly" \
    --tmpfs /app/media:rw,nosuid,nodev,mode=1777,size=134217728 \
    -e "SECRET_KEY=$SECRET" -e DATABASE_NAME=qa_restore \
    -e ALLOWED_HOSTS=localhost,127.0.0.1 -e PYTHONDONTWRITEBYTECODE=1 \
    -e DATABASE_USER=qa_restore -e "DATABASE_PASSWORD=$PW" \
    -e DATABASE_HOST=database -e DATABASE_PORT=5432 \
    -e CELERY_BROKER_URL=redis://redis:6379/0 \
    -e CELERY_RESULT_BACKEND=redis://redis:6379/1 \
    -e REDIS_CACHE_URL=redis://redis:6379/2 \
    "$IMAGE_WEB" /app/.venv/bin/python manage.py test \
      --settings=core.test_settings --verbosity=1 \
      > "$EVID/cp22_backend_sqlite_vps.log" 2>&1; then
  tail -n 12 "$EVID/cp22_backend_sqlite_vps.log" | tee -a "$LOG"
  log "CP-22: suite completa de tests Django finalizada con codigo 0 en VPS (SQLite aislado)."
else
  codigo=$?
  tail -n 25 "$EVID/cp22_backend_sqlite_vps.log" | tee -a "$LOG"
  log "CP-22: suite Django fallida en VPS, exit=$codigo; no afecta produccion."
  exit 21
fi

STEP=regresion_backend_postgres_vps
log "CP-22: ejecutando migraciones DATASETM contra test_qa_restore en PostgreSQL efimero."
if docker run --rm --name "$RUN_ID-unit-postgres" --network "$NET" \
    --memory=1536m --cpus=1.5 \
    --mount "type=bind,src=$COMPOSE_DIR/apps,dst=/app/apps,readonly" \
    --mount "type=bind,src=$COMPOSE_DIR/core,dst=/app/core,readonly" \
    --tmpfs /app/media:rw,nosuid,nodev,mode=1777,size=134217728 \
    -e "SECRET_KEY=$SECRET" -e DATABASE_NAME=qa_restore \
    -e ALLOWED_HOSTS=localhost,127.0.0.1 -e PYTHONDONTWRITEBYTECODE=1 \
    -e DATABASE_USER=qa_restore -e "DATABASE_PASSWORD=$PW" \
    -e DATABASE_HOST=database -e DATABASE_PORT=5432 \
    -e CELERY_BROKER_URL=redis://redis:6379/0 \
    -e CELERY_RESULT_BACKEND=redis://redis:6379/1 \
    -e REDIS_CACHE_URL=redis://redis:6379/2 \
    "$IMAGE_WEB" /app/.venv/bin/python manage.py test \
      apps.api.test_dataset_batch_migration \
      --settings=core.pg_migration_test_settings --verbosity=1 \
      > "$EVID/cp22_migraciones_postgres_vps.log" 2>&1; then
  tail -n 12 "$EVID/cp22_migraciones_postgres_vps.log" | tee -a "$LOG"
  log "CP-22: tests de migraciones PostgreSQL finalizados con codigo 0."
else
  codigo=$?
  tail -n 25 "$EVID/cp22_migraciones_postgres_vps.log" | tee -a "$LOG"
  log "CP-22: tests de migraciones PostgreSQL fallidos, exit=$codigo; no afecta produccion."
  exit 22
fi
STEP=terminado
log "CP-19 + CP-22: rendimiento, regresion Django y migraciones QA completados en replica temporal."

# Comprobacion HTTP publica desde el propio VPS: limitada a 4 GET anonimos.
# NO hace login, crawler, fuzzing, POST, active scan ni carga concurrente.
# El HTML de la SPA por si solo NO prueba que el JavaScript renderice.
STEP=smoke_publico_vps
log "CP-20/CP-23: comprobando cuatro GET publicos de solo lectura desde VPS."
python3 - > "$EVID/cp20_23_smoke_publico_vps.jsonl" <<'PY'
import json
import urllib.error
import urllib.request

urls = (
    "https://microplastscan.online/",
    "https://microplastscan.online/login",
    "https://microplastscan.online/registro",
    "https://microplasticos.duckdns.org/healthz/",
)
for url in urls:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "PFC-CP20-ReadOnly-20261114"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            info = {
                "endpoint": url,
                "status": resp.status,
                "server": resp.headers.get("Server"),
                "cf_ray": bool(resp.headers.get("CF-Ray")),
                "hsts": bool(resp.headers.get("Strict-Transport-Security")),
                "csp_enforced": bool(resp.headers.get("Content-Security-Policy")),
                "csp_report_only": bool(resp.headers.get("Content-Security-Policy-Report-Only")),
                "tipo": resp.headers.get_content_type(),
                "prueba": "HTTP anonima; no interpreta JS",
            }
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
        info = {"endpoint": url, "resultado": "ERROR", "tipo_error": type(exc).__name__}
        if isinstance(exc, urllib.error.HTTPError):
            info["status"] = exc.code
    print(json.dumps(info, ensure_ascii=False, sort_keys=True), flush=True)
PY
cat "$EVID/cp20_23_smoke_publico_vps.jsonl" | tee -a "$LOG"
STEP=terminado
log "CP-19/22 y smoke externo completados; sigue la carga sostenida y la cola QA."

# CP-19: sostener 30 VU durante 600 s contra Nginx aislado. Resultados
# por minuto, timeout 8 s, pausa 1 s/VU, interrupcion ante 5xx/timeout.
STEP=load_30vu_10min_aislado
RAM_PRE_CARGA=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
if (( RAM_PRE_CARGA < 4194304 )); then
  log "CP-19: carga 30VU cancelada por seguridad: menos de 4 GiB de RAM disponibles."
  exit 28
fi
log "CP-19: iniciando 30 VU durante 600s, solo GET de salud y dataset QA."
LOAD_RC=0
docker exec -i -e CP25_TEST_CARGA_SOSTENIDA=1 "$DJ" \
  /app/.venv/bin/python - < "$CHECKER" | tee "$EVID/cp19_30vu_10min.jsonl" || LOAD_RC=$?
if (( LOAD_RC )); then
  log "CP-19: carga sostenida incompleta o RNF fuera de umbral, exit=$LOAD_RC; la recuperacion QA se verificara igualmente."
fi

# CP-25: simular perdida de disponibilidad de Redis y worker SOLO en replica.
# La tarea usa la misma imagen QA del dump; se crea un nuevo Analisis en la
# copia, sin subir multimedia a produccion ni escribir sobre el volumen vivo.
STEP=preparacion_cola_aislada
log "CP-25: encolando una inferencia QA mientras el worker temporal esta apagado."
docker exec -i -e CP25_RECOVERY_PHASE=preparar "$DJ" /app/.venv/bin/python - < "$CHECKER" \
  | tee "$EVID/cp25_cola_preparacion.jsonl"
QA_ANALISIS_NUEVO=$(python3 - "$EVID/cp25_cola_preparacion.jsonl" <<'PY'
import json,sys
for line in open(sys.argv[1], encoding="utf-8"):
    if line.startswith("CP25_COLA_JSON="):
        data=json.loads(line.split("=", 1)[1])
        if data.get("estado") == "EN_COLA":
            print(int(data["id_analisis_qa_nuevo"]))
            break
else:
    raise SystemExit("No se pudo preparar el analisis QA")
PY
)
[[ "$QA_ANALISIS_NUEVO" =~ ^[0-9]+$ ]] || exit 24
LLEN_ANTES=$(docker exec "$RD" redis-cli LLEN analisis | tr -d '\r\n')
[[ "$LLEN_ANTES" =~ ^[0-9]+$ ]] && (( LLEN_ANTES > 0 )) || {
  log "CP-25: ERROR: no se encontro trabajo en la cola temporal"; exit 24;
}
log "CP-25: Redis AOF aislado contiene $LLEN_ANTES trabajo(s) antes del reinicio."

STEP=reinicio_redis_aislado
sleep 2
RESTART_START=$(date +%s)
docker restart -t 3 "$RD" >/dev/null
READY=0
for _ in $(seq 1 30); do
  if [[ "$(docker exec "$RD" redis-cli PING 2>/dev/null)" == PONG ]]; then READY=1; break; fi
  sleep 1
done
(( READY )) || { log "CP-25: ERROR: Redis aislado no recupero disponibilidad"; exit 25; }
LLEN_DESPUES=$(docker exec "$RD" redis-cli LLEN analisis | tr -d '\r\n')
[[ "$LLEN_DESPUES" =~ ^[0-9]+$ ]] && (( LLEN_DESPUES >= LLEN_ANTES )) || {
  log "CP-25: ERROR: desaparecieron tareas pendientes tras reiniciar Redis aislado"; exit 25;
}
log "CP-25: cola persistida con AOF tras reinicio ($LLEN_ANTES -> $LLEN_DESPUES)."

STEP=arranque_worker_aislado
RAM_PRE_WORKER=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
if (( RAM_PRE_WORKER < 4194304 )); then
  log "CP-25: worker YOLO QA cancelado por seguridad: menos de 4 GiB de RAM disponibles."
  exit 26
fi
# Solo esta carpeta de la COPIA admite nuevas imagenes anotadas por django.
mkdir -p "$WORK/media/analisis/segmentadas"
DJANGO_UID=$(docker exec "$DJ" id -u)
chown "$DJANGO_UID" "$WORK/media/analisis/segmentadas"
docker run -d --rm --name "$CW" --network "$NET" --network-alias celery-qa \
  --memory=3072m --cpus=1.5 \
  --mount "type=bind,src=$WORK/media,dst=/app/media" \
  -e "SECRET_KEY=$SECRET" -e ALLOWED_HOSTS=localhost,127.0.0.1 \
  -e DATABASE_NAME=qa_restore -e DATABASE_USER=qa_restore -e "DATABASE_PASSWORD=$PW" \
  -e DATABASE_HOST=database -e DATABASE_PORT=5432 \
  -e CELERY_BROKER_URL=redis://redis:6379/0 \
  -e CELERY_RESULT_BACKEND=redis://redis:6379/1 \
  -e REDIS_CACHE_URL=redis://redis:6379/2 -e ANALISIS_ASINCRONO=True \
  -e CP25_ENTORNO_AISLADO=1 -e OMP_NUM_THREADS=1 -e OPENBLAS_NUM_THREADS=1 \
  "$IMAGE_WEB" /app/.venv/bin/celery -A core worker --loglevel=warning \
    -Q analisis --concurrency=1 --pool=solo >/dev/null

STEP=verificacion_worker_aislado
log "CP-25: esperando YOLO real en un worker aislado y comprobando idempotencia."
docker exec -i -e CP25_RECOVERY_PHASE=verificar \
  -e CP25_RECOVERY_ANALYSIS_ID="$QA_ANALISIS_NUEVO" "$DJ" \
  /app/.venv/bin/python - < "$CHECKER" | tee "$EVID/cp25_cola_verificacion.jsonl"
RESTART_TOTAL=$(( $(date +%s) - RESTART_START ))
log "CP-25: reinicio Redis + arranque worker + tarea YOLO QA: $RESTART_TOTAL s. NO es RTO de failover real."
docker rm -f -v "$CW" >/dev/null 2>&1 || true

STEP=terminado
log "CP-19 y CP-25 ampliados: prueba sostenida y recuperacion de cola aislada finalizadas."
if (( LOAD_RC )); then
  log "CP-19: el veredicto de carga fue NO APROBADO, comprobar evidencia cp19_30vu_10min.jsonl."
  exit "$LOAD_RC"
fi
