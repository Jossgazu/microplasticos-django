# Incidente de imágenes privadas: HTTP 406, URL duplicada y refresh de Netlify Preview

**Fecha de los registros:** 6 de noviembre de 2026, 21:03–21:08 (America/Lima, equivalente a 7 de noviembre 02:03–02:08 UTC).  
**Entorno:** React/Vite en Netlify; backend Django/DRF, Nginx y Dokploy en DuckDNS.  
**Estado:** correcciones realizadas y probadas **en el repositorio local**; sin despliegue automático a Netlify/Dokploy. No se alteraron análisis ni archivos históricos.

## 1. Evidencias de los dos registros proporcionados

| Hora aproximada UTC | Evidencia | Interpretación |
|---|---|---|
| 02:03:24–02:03:26 | `GET /datasets-analisis/` primero 401; `GET /auth/csrf/` 200; `POST /auth/token/refresh/` 200; los GET posteriores 200 | El access anterior no servía, pero la sesión se restauró y la API continuó. Una primera respuesta 401, seguida de renovación exitosa, no significa por sí misma que la aplicación quede sin autenticar. |
| 02:03:40 | `POST /muestras/` 201 | Muestra creada por la API. |
| 02:03:48–02:03:54 | Nginx informa `a client request body is buffered to a temporary file` durante 3 subidas | Avisos de buffering a disco por cuerpo grande; no son errores HTTP ni prueban fallo de RAM. Revisar espacio disponible si el volumen de subidas aumenta. |
| 02:04:20–02:04:21 | Tres `POST /analisis/` 202 | Solicitudes aceptadas para proceso asíncrono; no demuestran por sí solas que YOLO haya terminado satisfactoriamente. |
| 02:04:28–02:04:57 | `GET /analisis/77/`, `/78/`, `/79/` 200 | Lecturas de estado/detalle OK. |
| 02:04:57–02:05:02 | `GET /api/v1/api/v1/private-media/analisis/{77,78,79}/{original,anotada}/` 404 | Duplicación del prefijo de API en el build publicado. El constructor centralizado `frontend/src/lib/apiUrl.ts` de la corrección anterior elimina ese error, pero debe publicarse el build correcto. |
| Consola del navegador | `GET https://microplasticos.duckdns.org/api/v1/private-media/...` 406 para originales y anotadas | El visor enviaba `Accept: image/*`. DRF realiza negociación de renderer **antes de ejecutar** la vista que devuelve `FileResponse`, y puede emitir `406 Not Acceptable` si solo tiene JSONRenderer. |
| 02:08:29 | En dominio **preview** `6aee8801f214dbaba9306c6e--microplasticosveee.netlify.app`, GET `/auth/csrf/` 200, POST `/auth/token/refresh/` 403 | Es compatible con un rechazo de CSRF por `Origin` no incluido en `CSRF_TRUSTED_ORIGINS` (el dominio preview no es el de producción). Para confirmar la causa exacta se requiere cuerpo de respuesta o registro `django.security.csrf`. No desactivar CSRF para resolverlo. |

## 2. Cambio para HTTP 406

1. **Frontend:** `frontend/src/lib/api.ts`, `descargarImagenProtegida()`: se envía `Accept: */*` en lugar de `image/*`. El cliente mantiene el **Bearer JWT**, comprueba que el código sea satisfactorio y valida después que la respuesta declare `Content-Type: image/*`. Las URLs de recursos privados siguen validadas, sin enviar tokens a hosts arbitrarios.
2. **Backend:** `apps/api/private_media.py`: se añade `PrivateFileContentNegotiation` únicamente a las tres rutas privadas para que no rechace `Accept: image/*`, `image/png`, `*/*` antes de la vista. El archivo autorizado mantiene su `Content-Type` real con `FileResponse` o cabecera `X-Accel-Redirect` (Nginx); los errores permanecen en JSON. **No se relajaron los permisos**: anónimo recibe 401 y propietario ajeno 404.
3. **Regresión backend:** `apps/api/test_private_media.py`, `test_accept_image_wildcard_no_bloquea_la_negociacion_ni_permisos`, prueba combinaciones de `Accept` y propietario/ajeno/anónimo. La suite de medios privados dio **15/15 OK** en SQLite temporal.
4. **Regresión frontend:** `frontend/src/lib/api.test.ts` comprueba que la descarga envía `Accept: */*`, Bearer JWT y una URL normalizada sin prefijo duplicado.

## 3. Despliegue recomendado

1. Comprobar `frontend/.env` y Netlify Environment Variables: **`VITE_API_URL=/api/v1`**. Las variables Vite se insertan en compilación, así que es obligatorio **recompilar y desplegar**. Comprobar que `frontend/public/_redirects` está en `dist/_redirects`: `/api/* https://microplasticos.duckdns.org/api/:splat 200`.
2. Publicar de manera coordinada el frontend y el backend Django; el cambio de `Accept` resuelve el problema en el visor incluso aunque el backend todavía no tenga la negociación extendida. Publicar Django permite a otros clientes usar `Accept: image/*` y soporta respuestas binarias correctamente.
3. En DevTools > Network, comprobar que una imagen autorizada solicita la **ruta canónica única** `/api/v1/private-media/analisis/79/original/` sobre el origen Netlify y envía `Accept: */*` y `Authorization: Bearer ...`. No compartir el JWT en capturas.
4. Comprobar respuesta 200 y `Content-Type: image/png` o `image/jpeg` con usuario propietario/admin. En anonimato debe mantenerse 401; con usuario ajeno, 404; en `/_private_media/` por URL directa, prohibido; `/media/` antiguo, prohibido.
5. Cargar panel/reporte con varias imágenes, alternar original/anotada, recargar, probar refresh, cerrar sesión y comprobar expiración del token. Si las imágenes requieren carga masiva, revisar límite de conexiones y caché privada **sin reutilizar blobs de otro usuario**.
6. En deploy previews, usar preferentemente **backend de staging con datos de prueba**. Si es imprescindible que una preview legítima acceda a la API real, añadir su **origen completo exacto** a `CSRF_TRUSTED_ORIGINS` y, si se comunica directamente con DuckDNS en lugar de usar el proxy, también a `CORS_ALLOWED_ORIGINS` en Dokploy. No añadir un wildcard permisivo para `*.netlify.app`; no desactivar validación de CSRF ni abrir CORS indiscriminadamente. Investigar el motivo exacto del 403 en `django.security.csrf` antes de hacerlo.

## 4. Límites

- Las capturas/logs de cliente identifican un `406` y el encabezado enviado en el código fuente; los nuevos tests demuestran el comportamiento corregido **localmente**, no que el VPS ya tenga el nuevo código.
- Un `202 Accepted` es entrada en cola, no finalización de inferencia. Confirmar estado final `COMPLETADO` o `ERROR` en los registros o reportes de cada análisis.
- El primer 401 seguido de refresh 200 es parte del flujo actual de sesión; si se repite en bucle hay que investigar cookies, JWT y condiciones de carrera.
- Los avisos `client request body is buffered` no requieren modificar Nginx sin medir carga, disco o latencia.

## 5. Evidencias reproducibles

- Test backend: `python manage.py test apps.api.test_private_media --settings=core.test_settings --noinput`.
- Suite backend completa: `python manage.py test apps.api --settings=core.test_settings --noinput`.
- Frontend: `npm run test`, `npm run lint`, `npm run build` dentro de `frontend/`.
- Reportes de la ejecución actual: `qa/practica9/seguridad/regresion_media_accept_20261106.log` y `qa/practica9/funcional/frontend_media_406_*.log`.
