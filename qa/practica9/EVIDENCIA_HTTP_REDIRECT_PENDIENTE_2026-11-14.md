# Práctica 9 — HTTP sin redirección a HTTPS

## Evidencia de producción antes de corregir

El administrador root comprobó desde el VPS Contabo
`curl -sSI http://microplasticos.duckdns.org/healthz/`.
Resultado **HTTP/1.1 404 Not Found**, `Content-Type: text/plain`,
sin cabecera `Location`. Cabecera Date:
`Sun, 15 Nov 2026 00:18:26 GMT`.
Una comprobación independiente desde Windows dio el mismo estado `404`.

HTTPS se mantiene operativo: Nginx sirve la API, `GET /healthz/` devolvió
`200`, los ficheros históricos bajo `/media/` devolvieron `403`, y
`private-media` anónimo devolvió `401`. No se debe tratar esta ausencia de
redirección como una nueva exposición pública de la imagen.

## Corrección versionada (requiere despliegue)

En `docker-compose.yaml` el servicio `nginx` tiene un router
`microplasticos-https` en el entrypoint `websecure`. Se añade un router
`microplasticos-http` en `web` con `redirectscheme.scheme=https` y
`redirectscheme.permanent=true`, ambos hacia el mismo servicio
`microplasticos-service` en puerto `80`. Así las peticiones HTTP
redirigen a HTTPS antes de pasar a la aplicación.

**No está aplicada en VPS hasta ejecutar el despliegue Compose.**
El verificador `verificar_router_traefik.py` se actualiza: el resultado
conforme espera exactamente **dos routers propios de Nginx** (HTTP redirect
y HTTPS aplicación), y **ninguno** sobre backend. Es intencional cambiar
el criterio anterior de un router único: ese criterio era válido solo
para el estado HTTPS previo a añadir la redirección.

## Criterios de aceptación

1. Docker inspect contiene exactamente dos routers sobre el dominio:
   `microplasticos-http` (web + middleware redirect) y
   `microplasticos-https` (websecure).
2. HTTP responde **301 o 308**, con `Location` HTTPS conservando la ruta.
3. HTTPS `GET /healthz/` responde **200**.
4. HTTPS `GET /media/analisis/originales/LL_C13.png` permanece en **403**.
5. HTTPS `private-media` anónimo responde **401**.
6. Faltan pruebas autenticadas con usuario propietario y usuario ajeno,
   y las pruebas CP-19 y CP-25 se mantienen pendientes por separado.

Fuentes: https://docs.dokploy.com/docs/core/guides/production-hardening
y https://doc.traefik.io/traefik/reference/dynamic-configuration/docker/
