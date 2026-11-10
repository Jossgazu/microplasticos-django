# Cierre técnico de RF/RNF y seguridad — microplásticos web

Fecha de revisión: 10 de noviembre de 2026. Frontend: https://microplasticosveee.netlify.app/; backend: https://microplasticos.duckdns.org/.

Esta guía distingue **código corregido localmente** de **cambios efectivamente desplegados**. No declara aprobada una prueba que todavía no ha sido repetida en producción. Antes de cualquier despliegue, crear un punto de retorno y revisar las variables, rutas y servicios reales de Dokploy.

## 1. Estado comprobado

| Control | Evidencia disponible | Estado de cierre |
|---|---|---|
| Acceso público a `/media/` | En producción la antigua URL `.../media/analisis/originales/LL_C13.png` respondió **HTTP 200 sin JWT**. `docker/nginx.conf` local ya bloqueaba la ruta, pero no era efectivo en el dominio. Se agregó middleware Django y regla Nginx insensible a mayúsculas. | **No cerrado en producción; crítico**. Requiere ruta correcta en Dokploy y HTTP 403/404 en el dominio. |
| Exportador CP-08 / fechas inválidas | Corrección de `parse_date` en vistas; pruebas de CSV con partículas, autenticación y fechas inválidas. Nueva regresión de filtros de muestras y análisis. | **Corrección local aprobada**; falta despliegue y HTTP 400 con sesión de prueba en el dominio. |
| Cobertura Django | Suite completa: **156 pruebas aprobadas**. La medición final `backend_cierre_20261110.json` con ramas instrumentadas arroja **90,89 % global** (79,53 % de ramas). | **Objetivo mínimo de 70 % cumplido en backend**. |
| Cobertura global React | **62 pruebas Vitest aprobadas** y **17,00 % de líneas** bajo `--coverage.all`; 16 archivos de pruebas. Se añadieron pruebas del panel, historial, reportes, filtros y exportación. | **Pendiente**: no equivale a 70 %. Nuevas pruebas elevan cobertura, pero faltan componentes y vistas del flujo. |
| PostgreSQL/restauración | **Respaldo y restauración completa de ensayo Docker Compose aprobados** con datos sintéticos; PostgreSQL restaurado en contenedor efímero **sin red**, `django_migrations` consultable, `media.tar` legible y hashes generados. Log `qa/practica9/seguridad/backup_restore_compose_20261110.log`. | **Procedimiento QA aprobado**; pendiente respaldo REAL de VPS y restauración de ese respaldo en staging. |
| Inferencias simultáneas | Con `code/bestv2/best.pt`: 3/3 inferencias CPU y 3/3 peticiones simultáneas concluidas en PostgreSQL QA local; una ejecución SQLite separada fue 2/3 por `database is locked`. | **Aprobada en PostgreSQL QA local**, no es ensayo de carga sostenida VPS. |
| OWASP en producción | ZAP pasivo, controles JWT/CSRF/roles y cookies; CSP todavía report-only y la ruta antigua `/media/` expuesta. | **Parcial**, sin certificación de ausencia de vulnerabilidades. |

### Registro de regresiones

```powershell
# Desde /django-microplasticos, PowerShell local:
.\.venv\Scripts\python.exe manage.py test apps.api --settings=core.test_settings --noinput
cd frontend
npm ci
npm test
npm run test:coverage
npm run build
npm run lint
```

Los ensayos Django usan SQLite aislado y NO consultan PostgreSQL de producción. Las pruebas Vitest usan datos/mocks o IndexedDB simulado y no son sustituto de E2E con navegador. Para reportar 70 % del frontend sin alterar el denominador, aumentar pruebas y ejecutar `npm run test:coverage` hasta que **All files / líneas** supere 70 %. Ya se ampliaron las pruebas de `PanelPage`, `HistorialPage` y `ReportePage`. Priorizar ahora `Home`, `ProgresoPage`, vistas administrativas, `AppShell`, `GrupoAnalisis`, componentes compartidos, hooks y el flujo Google Maps. No cambiar la cobertura para excluir vistas sin pruebas.

**Importante sobre Git:** la `.gitignore` del proyecto excluye deliberadamente `frontend/` y `code/`, y se han conservado esas exclusiones. Los cambios de pruebas/dependencias del frontend existen localmente, pero **no se enviarán con `git push` de este repositorio** a menos que se integren de manera intencional en el repositorio/build que publique Netlify. Las nuevas excepciones de `.gitignore` sólo habilitan tres scripts de QA/backups para versionado. No subir `.env`, backups, JPG/PNG de investigadores ni pesos `.pt` por accidente.

## 2. Cerrar primero la exposición de archivos multimedia

El middleware `core.security.LegacyPublicMediaBlockMiddleware` devuelve **404** para cualquier método que llegue a Django por `/media` o `/media/`. No modifica `/api/v1/private-media/`. La configuración Nginx `docker/nginx.conf` devuelve **403** para esas rutas y utiliza `/_private_media/` (sin espacio) como ubicación interna, accesible sólo mediante `X-Accel-Redirect` luego de autenticar en Django.

**La causa pendiente NO se arregla sólo con el middleware**: si Nginx sirve `/media` directamente, Django nunca recibe la solicitud. Y si Dokploy apunta el dominio a otro Nginx/servicio, el archivo del repositorio no tiene efecto.

1. En Dokploy, abrir la aplicación **Docker Compose activa** → **Domains**. Identificar el servicio al que apunta `microplasticos.duckdns.org`. Si hay un servicio `nginx` frontal que monta esta configuración, el dominio debe ir a **ese servicio, puerto interno 80**, no al `backend:8000`. Confirmar además que `nginx` y `backend` comparten una red Docker y que Nginx monta `backend_media` **sólo lectura** en `/var/www/media`. No crear un segundo router que siga enviando tráfico al viejo servidor.
2. En el VPS, ubicar la carpeta y el archivo **reales** del Compose (pueden diferir de `docker/docker-compose.yaml` del repositorio). Verificar con:

   ```sh
   docker compose -f /RUTA/ACTIVA/docker-compose.yaml config --services
   docker compose -f /RUTA/ACTIVA/docker-compose.yaml ps
   docker compose -f /RUTA/ACTIVA/docker-compose.yaml exec nginx nginx -t
   docker compose -f /RUTA/ACTIVA/docker-compose.yaml exec nginx sh -c \
     'nginx -T 2>&1 | grep -E "location.*media|proxy_pass|internal"'
   ```

3. Si `nginx` no existe o no usa la configuración actual, ajustar **la definición real de Dokploy**, no sustituir ciegamente el Compose que ya funciona. Verificar que la regla `/media` esté antes de cualquier regla de archivos públicos. Tras aprobar la configuración, hacer **Redeploy** de la aplicación Compose o recargar Nginx (`nginx -t` seguido de `nginx -s reload`) si el archivo está montado. Los cambios de dominio Compose requieren un nuevo despliegue para que Traefik lea las etiquetas.
4. Desde una máquina externa ejecutar:

   ```sh
   python scripts/verificar_bloqueo_media.py --base https://microplasticos.duckdns.org
   curl -I https://microplasticos.duckdns.org/media/analisis/originales/LL_C13.png
   curl -I https://microplasticos.duckdns.org/api/v1/private-media/analisis/999/original/
   ```

   **Aprobación:** la URL heredada responde 403/404/410, no 200/206; la privada sin JWT da 401; una imagen propia se puede abrir desde React con JWT válido (200), otra cuenta no puede obtenerla. Repetir con `.png`, `.jpg`, `.zip` y `.pt` antiguos. **Mientras el dominio público siga con 200, reportar RNF de confidencialidad como NO aprobado.**

## 3. Corregir y publicar la validación del exportador

En `apps/api/views.py`, para `fecha_desde`/`fecha_hasta`, `parse_date` está protegido contra `ValueError`; una fecha sintácticamente válida pero imposible (`2026-15-60`) recibe HTTP 400. La prueba nueva `apps/api/test_export_csv_cp08.py` cubre CSV con y sin partículas, filtrado por IDs, segregación de usuarios, y filtros de fecha inválidos en exportación, muestras y análisis.

**Acción:** integrar los cambios backend en el despliegue Dokploy existente, ejecutar las migraciones habituales si el release las requiere (este cambio específico no añade migraciones), y realizar una prueba con **cuenta QA**, no administradora:

```sh
# No imprimir tokens en el informe ni colocarlos en scripts publicados.
# Con el token de la cuenta QA como variable temporal de la terminal:
curl -i -G 'https://microplasticos.duckdns.org/api/v1/resultados/exportar/' \
  --data-urlencode 'fecha_desde=2026-15-60' \
  -H "Authorization: Bearer $QA_ACCESS_TOKEN"
```

**Aprobación:** respuesta HTTP 400 (JSON explicativo), no 500; consulta correcta con fecha real exporta CSV, y un usuario ajeno no puede exportar partículas de otra cuenta. Incluir captura de Network y versión/hash de commit desplegado. No asumir que los cambios locales ya están en producción.

## 4. Respaldo y restauración REAL de PostgreSQL y multimedia

**Nunca restaurar sobre PostgreSQL productivo.** El siguiente procedimiento necesita espacio libre suficiente y acceso `docker compose` en el VPS. Identificar el Compose correcto antes de ejecutarlo. El respaldo incluye PostgreSQL **y `/app/media`**, pero NO garantiza por sí solo una copia de `MODEL_PATH` si ese checkpoint está empaquetado fuera de `/app/media`; conservar también el artefacto y la huella SHA-256 del modelo, las variables seguras y la versión de la imagen.

```sh
# Dentro de una copia del repositorio donde estén disponibles estos scripts:
sh scripts/backup_postgres_dokploy.sh \
  /RUTA/ACTIVA/docker-compose.yaml /root/pfc-backups

# Elegir un par del mismo instante UTC, sin sobreescribir nada:
sh scripts/verificar_restore_postgres_aislado.sh \
  /root/pfc-backups/postgres_YYYYMMDDTHHMMSSZ.dump \
  /root/pfc-backups/media_YYYYMMDDTHHMMSSZ.tar
```

El script de restauración crea **otro Postgres 16** sin red ni puertos, restaura el volcado, consulta `django_migrations` y destruye el contenedor. El archivo multimedia se verifica como tar legible; para cerrar una exigencia de **recuperación integral**, restaurarlo también en un almacenamiento staging independiente y abrir allí una imagen original/anotada con su ACL. No borrar ni modificar el volumen real. Guardar la copia cifrada fuera del VPS y registrar RPO/RTO reales al final de un simulacro de restauración completa.

La prueba automática hecha en este proyecto con un Compose sintético produjo **APROBADO para respaldo y restauración**; la restauración del contenido real del VPS sigue pendiente hasta ejecutarse con su propio backup y documentar evidencias.

## 5. Carga sostenida y concurrencia de inferencias en VPS staging

No repetir una prueba de estrés YOLO directamente sobre `microplasticos.duckdns.org`: puede consumir CPU/RAM, llenar la cola Celery y afectar usuarios. Clonar servicios y tamaño de recursos en **staging**, con PostgreSQL, Redis/Celery, el checkpoint `bestv2/best.pt` que se desea evaluar y fotos de QA sin datos personales. Capturar recursos con `qa/practica9/rendimiento/monitoreo_vps_staging.sh` (usar el Compose correcto al ejecutar en staging).

```sh
# En la máquina desde la que se ejecuta k6; SOLO staging:
k6 run -e API_BASE=https://STAGING_DOMINIO \
  -e SLO_P95_MS=2000 \
  --summary-export=resumen_sostenido.json \
  qa/practica9/rendimiento/carga_sostenida_staging.k6.js

# Inferencia real: sólo con usuario QA, muestra QA creada y foto autorizada:
k6 run -e API_BASE=https://STAGING_DOMINIO \
  -e ACCESS_TOKEN="$QA_ACCESS_TOKEN" -e MUESTRA_ID="$MUESTRA_QA_ID" \
  -e IMAGE_FILE=qa/fixtures/micrografia_prueba.png \
  --summary-export=resumen_yolo.json \
  qa/practica9/rendimiento/carga_yolo_solo_staging.k6.js
```

La primera prueba realiza **2 VU durante 3 minutos** sólo sobre `/healthz/`; su meta p95 de 2000 ms es una **propuesta**, no una conclusión histórica. La segunda envía análisis reales con escalado y espera su finalización; dimensionar los VU al worker y memoria de staging. Recopilar p95, errores, tiempo de espera, procesamientos completos, CPU, RAM, cola Celery, tiempo por inferencia y respuesta del API. Registrar fecha, imagen, checkpoint SHA256, configuración del VPS y criterio de aceptación **acordado previamente**. Ejecutar un ensayo más prolongado sólo si el entorno tolera la prueba inicial.

**No confundir** las 3/3 solicitudes que aprobaron PostgreSQL local con una prueba de carga sostenida contra el VPS. Ni la disponibilidad mensual se acredita con unos minutos de `GET /healthz/`: requiere medición monitorizada durante el período acordado.

## 6. Cambios mínimos y orden de publicación

1. **Antes:** copia de la base y media, snapshot del VPS si está disponible, referencia del último commit e imagen Docker funcionando, captura de Dokploy Domains y configuración Nginx activa.
2. **Revisar:** `git diff --check`, Django 156 tests, lint/build React, `nginx -t`, ejecución de restore sintético. Inspeccionar `git status` para no añadir logs, imágenes personales, `.coverage`, backup o `.env`.
3. **Versionar backend:** `git add .gitignore apps/api/views.py apps/api/test_export_csv_cp08.py apps/api/test_legacy_media_block.py core/settings.py core/security.py docker/nginx.conf scripts/backup_postgres_dokploy.sh scripts/verificar_restore_postgres_aislado.sh scripts/verificar_bloqueo_media.py qa/practica9/rendimiento/carga_sostenida_staging.k6.js GUIA_CIERRE_TECNICO_PFC_2026-11-10.md` (evitar `git add .`). Revisar diff y commitear una vez aprobado.
4. **Dokploy:** desplegar el backend con esta configuración, confirmar el router `microplasticos.duckdns.org` y la prioridad del Nginx protegido, probar la ruta antigua, privada y exportador. Si hay regresión, regresar a la imagen anterior y revisar los logs antes de nuevos cambios.
5. **Netlify/frontend:** **no hace falta desplegar nueva interfaz por los tests agregados**; su fuente está excluida de Git en este repositorio. Mantener las pruebas y dependencias en la fuente del frontend que se versione para Netlify. No modificar la ruta proxy Netlify sin necesidad.
6. **Cierre académico:** solo cambiar los estados de RF/RNF y OWASP cuando se adjunte resultado obtenido, configuración, fecha, log/captura, criterio y verificador. Mantener abiertos la disponibilidad mensual, cobertura React global y restauración real completa hasta tener evidencia.

### Notas de seguridad adicionales

El `npm audit --omit=dev` del frontend devolvió **cero vulnerabilidades conocidas en dependencias de producción** durante esta revisión, pero el audit de todas las dependencias mostró alertas en herramientas de desarrollo (`vitest`/`tinypool` y otras). Actualizar el toolchain de pruebas en una tarea separada con regresión y control de compatibilidad; no ejecutar un `npm audit fix --force` a ciegas en este despliegue.

La CSP observada en los dominios sigue en modo `Report-Only`. Cambiarla a una política obligatoria requiere medir previamente las dependencias reales de React, Google Maps y demás recursos y pasar una regresión E2E: no declararla segura o aplicada con la información actual.
