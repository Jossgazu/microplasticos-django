# Práctica 9 — Router duplicado del backend, 14/11/2026

## Resultado del diagnóstico root

Se ejecutó `docker ps -q | xargs -r docker inspect` desde la sesión root del VPS
y se encontraron **tres routers con Host(`microplasticos.duckdns.org`)**:

| Contenedor | Router | Servicio de destino | Prioridad |
|---|---|---|---|
| nginx-1 | microplasticos-https | microplasticos-service | default |
| backend-1 | tesismicroplasticos-back-db-yxtkgc-6-web | tesismicroplasticos-back-db-yxtkgc-6-web | default |
| backend-1 | tesismicroplasticos-back-db-yxtkgc-6-websecure | tesismicroplasticos-back-db-yxtkgc-6-websecure | default |

Los contenedores Nginx y backend tienen ambas redes:
`dokploy-network` y `tesismicroplasticos-back-db-yxtkgc_default`.

El router HTTPS del backend compite con el HTTPS manual de Nginx para
el mismo dominio. Esto explica el hallazgo previo: la ruta histórica
devolvió **403 internamente desde Nginx**, pero **404 públicamente con
`Server: gunicorn`**. El archivo ya no se entrega anónimamente; sin embargo,
se debe corregir el bypass y validar descargas privadas con propietario y
usuario ajeno antes de cerrar H-09-06.

## Corrección de infraestructura propuesta

Dokploy inyecta labels en Compose a partir de su pestaña **Domains**.
En el servicio Compose de Dokploy, revisar `Domains` y eliminar **solo**
la asignación del dominio `microplasticos.duckdns.org` al servicio
`backend` (puerto 8000). Conservar el router manual de `nginx` a
`microplasticos-service` (puerto 80). Esto NO borra el dominio DNS.

Después, revisar **Preview Compose** y desplegar Compose desde Dokploy
en una ventana de mantenimiento; para Compose, las modificaciones de
Domains requieren redeploy. Verificar que quedan **únicamente** las labels
de router Nginx usando:

`docker ps -q | xargs -r docker inspect | python3 qa/practica9/verificar_router_traefik.py`

Resultado esperado: `cantidad=1`, `veredicto=CONFORME`, router Nginx
`websecure` sobre puerto `80`. Después probar `GET /healthz/=200`,
imagen histórica anónima `403/404/410`, endpoint privado anónimo `401` y
descarga privada de QA: dueño `200`, ajeno `403/404`.

**No cerrar H-09-06 mientras subsistan routers duplicados o falte la prueba
autenticada.** CP-19 (30 VU/600 s) y CP-25 (AOF/Celery/YOLO) son pendientes
independientes. No eliminar contenedores, redes ni routers a ciegas.

Fuentes oficiales: https://docs.dokploy.com/docs/core/docker-compose/domains
y https://docs.dokploy.com/docs/core/domains
