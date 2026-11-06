#!/bin/sh
# POSIX sh; ejecutar SOLO en VPS staging con Docker y Compose disponibles.
# Salida log para correlacionar segundos de k6, contenedores, RAM y CPU.
# Ejemplo: sh monitoreo_vps_staging.sh > monitoreo_vps_YYYYMMDD.log
set -eu
INTERVALO="${INTERVALO:-5}"
MUESTRAS="${MUESTRAS:-36}"
i=0
while [ "$i" -lt "$MUESTRAS" ]; do
  printf '\n===== UTC %s MUESTRA %s =====\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$i"
  (uptime || true)
  (free -m || true)
  (df -h / || true)
  (docker stats --no-stream --format '{{.Name}}|CPU={{.CPUPerc}}|MEM={{.MemUsage}}|NET={{.NetIO}}' || true)
  (docker compose ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}' || true)
  i=$((i+1))
  sleep "$INTERVALO"
done
