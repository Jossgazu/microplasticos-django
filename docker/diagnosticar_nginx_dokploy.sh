#!/bin/sh
# DiagnÃ³stico de solo lectura: ejecutar desde la carpeta con docker-compose.yaml.
# Uso: sh docker/diagnosticar_nginx_dokploy.sh [directorio-del-compose]
# No reinicia ni recrea servicios; no imprime variables de entorno ni secretos.

set -u

directorio=${1:-.}
if [ ! -d "$directorio" ]; then
    printf 'ERROR: no existe el directorio %s\n' "$directorio" >&2
    exit 2
fi
cd "$directorio" || exit 2

if ! command -v docker >/dev/null 2>&1; then
    printf 'ERROR: Docker no estÃ¡ disponible en PATH.\n' >&2
    exit 2
fi

if [ -f docker-compose.yaml ]; then
    archivo=docker-compose.yaml
elif [ -f docker-compose.yml ]; then
    archivo=docker-compose.yml
else
    printf 'ERROR: no se encontrÃ³ docker-compose.yaml ni docker-compose.yml en %s\n' "$(pwd)" >&2
    exit 2
fi

printf '\n[1/6] Servicios del proyecto (solo lectura)\n'
if ! docker compose -f "$archivo" ps nginx backend; then
    printf 'ERROR: no se pudo consultar Docker Compose.\n' >&2
    exit 2
fi

nginx_id=$(docker compose -f "$archivo" ps -q nginx) || exit 2
backend_id=$(docker compose -f "$archivo" ps -q backend) || exit 2
if [ -z "$nginx_id" ] || [ -z "$backend_id" ]; then
    printf 'ERROR: nginx o backend no tienen un contenedor activo. Revisar estados anteriores.\n' >&2
    exit 1
fi

printf '\n[2/6] Redes/IP y alias de ambos contenedores\n'
docker inspect --format \
    '{{.Name}}{{range $nombre, $red := .NetworkSettings.Networks}} {{$nombre}}={{$red.IPAddress}} aliases={{$red.Aliases}}{{end}}' \
    "$nginx_id" "$backend_id" || exit 1

printf '\n[3/6] ConfiguraciÃ³n Nginx activa (resolver y upstream)\n'
if ! docker exec "$nginx_id" nginx -t; then
    printf 'AVISO: Nginx rechaza su configuraciÃ³n actual.\n' >&2
fi
docker exec "$nginx_id" nginx -T 2>&1 |
    grep -E 'resolver 127[.]0[.]0[.]11|resolver_timeout|django_upstream|proxy_pass' ||
    printf 'AVISO: no aparecen reglas esperadas en la configuraciÃ³n Nginx activa.\n'

printf '\n[4/6] ResoluciÃ³n DNS de backend desde Nginx\n'
if ! docker exec "$nginx_id" getent hosts backend; then
    printf 'AVISO: nginx no puede resolver el nombre backend.\n' >&2
fi

printf '\n[5/6] Acceso HTTP directo desde Nginx al backend\n'
if docker exec "$nginx_id" wget -S -O /dev/null -T 8 \
    --header 'Host: microplasticos.duckdns.org' \
    http://backend:8000/healthz/; then
    printf 'OK: backend responde desde la red de nginx.\n'
else
    printf 'AVISO: no hubo respuesta HTTP exitosa directa; revisar redes, backend y Host permitido.\n' >&2
fi

printf '\n[6/6] Respuesta pasando por Nginx local (puerto 80 del contenedor)\n'
if docker exec "$nginx_id" wget -S -O /dev/null -T 8 \
    --header 'Host: microplasticos.duckdns.org' \
    http://127.0.0.1/healthz/; then
    printf 'OK: Nginx enruta la peticiÃ³n al backend.\n'
else
    printf 'AVISO: Nginx no logrÃ³ entregar la ruta /healthz/. Comparar IP de los logs con el paso 2.\n' >&2
fi

printf '\nSi aparecen respuestas 502 intermitentes tras recrear backend, compare\n'
printf 'la IP indicada por el log upstream con la IP actual del paso 2.\n'
printf 'Revise tambiÃ©n si el alias "backend" se repite en dokploy-network\n'
printf 'entre proyectos: la resoluciÃ³n puede apuntar a otra aplicaciÃ³n.\n'
printf 'No se reiniciÃ³ ni modificÃ³ ningÃºn contenedor.\n'
