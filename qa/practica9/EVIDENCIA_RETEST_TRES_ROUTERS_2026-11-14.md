# Práctica 9 — revalidación de tres routers Traefik

**Fecha del encabezado HTTPS del usuario:** 14/11/2026 23:52:13 GMT.  
**Entorno:** VPS Contabo `vmi3196140`, Dokploy Compose, dominio `microplasticos.duckdns.org`.

## Ejecución real en VPS (proporcionada por administrador root)

Se recuperó del repositorio el comprobador `verificar_router_traefik.py` y se
ejecutó con el JSON de `docker inspect` de contenedores activos. Resultado:

| Contenedor | Router | Servicio | Puerto | Entrypoint |
|---|---|---|---|---|
| nginx-1 | microplasticos-https | microplasticos-service | 80 | websecure |
| backend-1 | tesismicroplasticos-back-db-yxtkgc-6-web | tesismicroplasticos-back-db-yxtkgc-6-web | 8000 | web |
| backend-1 | tesismicroplasticos-back-db-yxtkgc-6-websecure | tesismicroplasticos-back-db-yxtkgc-6-websecure | 8000 | websecure |

**Cantidad = 3; veredicto = NO_CONFORME.**

### Comprobaciones HTTP externas

- `HEAD /media/analisis/originales/LL_C13.png`: **HTTP/2 404**, `server: gunicorn`, `cache-control: private, no-store, max-age=0`.
- `GET /healthz/`: **HTTP 200**.

Estas respuestas acreditan que la ruta histórica no entregó la imagen y que el
endpoint de salud funciona, **pero no corrigen la competencia de routers** ni
prueban el funcionamiento de `X-Accel-Redirect` en descargas autenticadas.

## Causa y acción propuesta

La instancia Compose aún tiene dos routers auto-generados en `backend` para
el mismo Host que el router Nginx definido manualmente. La configuración
`Domains` de Dokploy añade estas labels al desplegar Compose; no basta con
publicar un commit o ejecutar el comprobador. Antes de declarar la corrección:

1. Retirar **únicamente** la asignación de `microplasticos.duckdns.org` al
   servicio `backend:8000` desde la pestaña Domains del Compose de Dokploy.
2. Mantener el router `microplasticos-https` del servicio `nginx:80` ya
   definido en `docker-compose.yaml`, y confirmar en Preview Compose que
   no aparecen más las labels `...-6-web`/`...-6-websecure` de backend.
3. Redesplegar Compose en ventana de mantenimiento y volver a ejecutar el
   comprobador sobre **contenedores nuevos**. Exigir cantidad **1**,
   `websecure`, servicio Nginx y puerto **80**.
4. Retestar `GET /healthz/` = **200**, ruta `/media/` denegada, `private-media`
   anónimo **401**; además validar con cuentas QA que propietario recibe
   el recurso **200** y otro usuario recibe **403/404**.

**Estado actual de H-09-06: exposición anónima histórica mitigada, pero
enrutamiento y control de propietarios aún PENDIENTES.** No marcar conforme.

Fuentes oficiales: https://docs.dokploy.com/docs/core/docker-compose/domains
y https://docs.dokploy.com/docs/core/domains
