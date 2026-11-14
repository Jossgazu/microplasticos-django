# H-09-06 — Remediación de medios históricos (Práctica 9)

## Situación y alcance

El 14/11/2026 una URL histórica **concreta** bajo `/media/analisis/originales/`
devolvió HTTP **200** sin autorización. `/media/` devolvió **403** y
`/api/v1/auth/perfil/` devolvió **401**. Una respuesta 403 en el directorio
no acredita que los archivos estén protegidos. El middleware de Django ya
bloquea el acceso a `/media/` y el archivo versionado `docker/nginx.conf`
contiene una regla 403; sigue sin demostrarse que esa configuración sea la
efectivamente utilizada por el hostname público.

## Operación autorizada

El script `scripts/remediacion_media_vps_admin.sh` requiere operador **root**
con ventana de mantenimiento, porque su única modificación permitida es
recrear el servicio **nginx** del Compose si detecta que la configuración
activa no coincide con el archivo versionado. Antes de modificar nada:

- Verifica la sintaxis Nginx y Compose.
- Guarda configuración anterior y huellas SHA-256 en
  `/root/pfc_p9_media_fix/<fecha UTC>/`.
- Si el archivo versionado ya coincide con el cargado y persiste el 200,
  aborta **sin reiniciar**: posiblemente el tráfico pasa por otro router
  Traefik o Nginx duplicado.

Tras la operación realiza HEAD (sin descargar archivos) de la URL histórica,
del directorio y del perfil anónimo. Para `/healthz/` utiliza **GET**,
porque su vista rechaza HEAD con 405 aunque el servicio esté saludable. **Solo un código
403/404/410 en la URL concreta y una API saludable** permite considerar la
corrección técnica preliminar; el cierre formal exige además acceso de
propietario y denegación a usuario ajeno. El script no toca datos ni
promueve el usuario restringido `pfcqa`.

## Ejecución en el VPS (por administrador, no por la cuenta QA)

```bash
cd /etc/dokploy/compose/tesismicroplasticos-back-db-yxtkgc/code
bash scripts/remediacion_media_vps_admin.sh
```

No se debe afirmar que este procedimiento se ejecutó por el hecho de que
el script esté versionado. Registrar fecha UTC, SHA del commit y el contenido
de `veredicto.txt`, omitiendo secretos. Si falla tras el reinicio, la
configuración anterior queda respaldada para diagnóstico y posible reversión
**manual**; no restaurar automáticamente una versión que exponía los medios.

## Pruebas relacionadas

- `apps/api/test_legacy_media_block.py`: prueba local de bloqueo Django.
- `scripts/verificar_bloqueo_media.py`: comprobación externa HEAD pasiva.
- `evidencias_practica9_2026-11-13/CP-26`: registros de estado y re-test.
- CP-19 (30 VU / 600 s) y CP-25 (AOF/Celery/YOLO en réplica) requieren la
  actualización separada del pin SHA-256 del ejecutor restringido.

## Evento real del 14/11/2026 y corrección del validador

La persona administradora ejecutó el script original del commit `53003f7`.
Su salida acredita copia de seguridad en
`/root/pfc_p9_media_fix/20261114T232609Z/`, diferencia entre los SHA de
Nginx antes de la operación y recreación **exclusivamente** del contenedor
Nginx. La URL histórica pasó de **HEAD 200 a HEAD 404**, la raíz multimedia
devolvió **404** y el perfil anónimo **401**. El script terminó con error
porque pidió `HEAD /healthz/` y obtuvo **405**.

En el retest independiente mediante HTTP público se observó
`GET /healthz/` **200**, `HEAD /healthz/` **405**,
`GET` y `HEAD` de la imagen histórica **404**, `GET` de perfil
anónimo **401** y `HEAD` de ruta privada anónima **401**.
La corrección presente cambia el control de salud del script a GET; ello
elimina un **falso negativo del validador** y no representa una nueva
remediación ni significa que se haya vuelto a ejecutar el script en VPS.

**Riesgo pendiente:** las cabeceras observadas en el retest identificaron
al servidor como `gunicorn` y no como `nginx`. Antes del cierre
definitivo debe verificarse la ruta real en Traefik, la aplicación de
`X-Accel-Redirect` y el acceso legítimo a un archivo de un propietario
sin permitir acceso a una cuenta ajena. No usar ID de terceros para ese
ensayo.
