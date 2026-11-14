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
del directorio, del perfil anónimo y de `/healthz/`. **Solo un código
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
