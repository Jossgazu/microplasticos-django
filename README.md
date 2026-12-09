# Backend de Microplásticos

API REST en Django para registrar muestras, analizar imágenes microscópicas con el modelo YOLO11 del proyecto y consultar o exportar los resultados.

## Integración y entrega continuas

GitHub Actions valida cada push de rama y cada pull request con Ruff, la suite de Django, migraciones en PostgreSQL 16 y una prueba HTTP con Nginx. Cuando pasan los controles, construye la imagen del backend y ejecuta `manage.py check` dentro del contenedor.

En los pushes a `master`, el mismo flujo publica la imagen verificada en `ghcr.io/jossgazu/microplasticos-django:<SHA-del-commit>`. El despliegue del VPS se gestiona en Dokploy.

## Funcionalidad incluida

- Registro de investigadores e inicio de sesión con correo o nombre de usuario.
- Tokens JWT de acceso y refresco, rotación de refresco, cierre de sesión y perfil.
- Aislamiento de muestras, análisis y resultados por usuario.
- Validación de imágenes JPEG, PNG y WebP de hasta 10 MB.
- Inferencia real con `modelos/best.pt`, imagen anotada y partículas persistidas.
- Cuando el checkpoint activo es YOLO `segment`, cada partícula registra los vértices
  `segmentacion_xy` (píxeles en la imagen original), el color `color_rgb` promedio
  exclusivamente dentro de su máscara y `fuente_color=MASCARA`. El área registrada
  es la de la máscara, convertida mediante `UM_POR_PIXEL`. Los modelos `detect`
  siguen funcionando con cajas: `segmentacion_xy=null`, `fuente_color=CAJA`,
  y `color_rgb` aproximado a partir de los píxeles del rectángulo.
- Reportes agregados y exportación CSV.
- Administración de usuarios y catálogo de modelos YOLO preentrenados: incluye el predeterminado y permite importar otros `.pt`, renombrarlos, versionarlos y activar cualquiera sin entrenar en el servidor.
- Frontend React conectado a todos estos flujos, sin datos simulados.
- OpenAPI 3, Swagger UI y ReDoc.

## Ejecutar en local

Requisitos: Python 3.12 o superior, `uv` y PostgreSQL.

1. Copia `.env.example` como `.env` y completa los valores de base de datos y `SECRET_KEY`.
2. Instala dependencias y aplica migraciones:

```bash
uv sync
uv run python manage.py migrate
```

3. Inicia el backend:

```bash
uv run python manage.py runserver 8000
```

La API queda en `http://localhost:8000/api/v1/`.

### Activar segmentación y RGB de las partículas

El checkpoint incluido `modelos/best.pt` se comprobó como tarea `detect`, no
`segment`. Por tanto, **no puede producir máscaras reales**. Para registrar
contornos y colores sin fondo debe importarse y activarse un checkpoint YOLO
entrenado con anotaciones de segmentación (polígonos), no sólo bounding boxes.
La pantalla de administración ya admite pesos `.pt` de tipo `detect` o `segment`.

Después de desplegar el backend, la migración `0011_particula_segmentacion_color`
añade las columnas sin borrar los análisis existentes. El Dockerfile ejecuta
`manage.py migrate` al iniciar. Los análisis históricos no adquieren máscaras
retroactivamente: es necesario procesar de nuevo sus imágenes con un modelo
de segmentación. El reporte React y el CSV distinguen máscaras reales de la
estimación basada en cajas y muestran las coordenadas y valores RGB persistidos.

## Docker

```bash
docker compose up --build
```

El contenedor instala las bibliotecas necesarias para OpenCV y utiliza el checkpoint incluido en `modelos/best.pt`.

En la configuración recomendada, Nginx recibe el tráfico de Traefik, publica `/media/` desde el volumen `backend_media` y proxyfica el resto a Gunicorn. Como respaldo, `core/urls.py` incluye una ruta explícita que permite a Django entregar esos archivos con `DEBUG=False` cuando la plataforma todavía envía `/media/` directamente a Gunicorn; no requiere activar el modo de depuración. Después de actualizar esta configuración, reconstruye y levanta los servicios sin eliminar los volúmenes:

```bash
docker compose up -d --build backend nginx
```

Mantén `SECRET_KEY` estable entre despliegues: cambiarla invalida todos los JWT emitidos. Un acceso caduca después de 15 minutos y el frontend solicita uno nuevo mediante `/api/v1/auth/token/refresh/`; si el refresco también fue invalidado o expiró, el usuario debe volver a iniciar sesión.

### Diagnosticar 502 / CORS entre Netlify y Dokploy

La web de Netlify usa `https://microplasticosveee.netlify.app` y consume
`https://microplasticos.duckdns.org/api/v1/`. Ese origen está autorizado por
Django en `CORS_ALLOWED_ORIGINS`. La ruta `GET /healthz/` devuelve HTTP 200
cuando Gunicorn y PostgreSQL están disponibles, o HTTP 503 si falla la base de
datos. No requiere autenticación.

Si el navegador muestra simultáneamente **502 Bad Gateway** y un error CORS,
primero se debe reparar la comunicación Nginx → Django: un 502 generado por
Nginx no contiene las cabeceras CORS de Django.

En el directorio del despliegue del VPS:

```bash
docker compose ps
docker compose logs --tail=100 backend database nginx
docker compose exec nginx wget --header='Host: microplasticos.duckdns.org' -S -O /dev/null http://backend:8000/healthz/
docker compose exec backend python3 -c 'import urllib.request; print(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8000/healthz/", headers={"Host":"microplasticos.duckdns.org"}), timeout=5).status)'
```

Comprueba las variables en Dokploy **sin compartir secretos**:

- `ALLOWED_HOSTS` debe contener `microplasticos.duckdns.org`.
- `DATABASE_HOST` debe ser `database` (nombre del servicio interno de Compose).
- `POSTGRES_DB`, `POSTGRES_USER` y `POSTGRES_PASSWORD` deben coincidir con
  `DATABASE_NAME`, `DATABASE_USER` y `DATABASE_PASSWORD`. Si PostgreSQL ya tiene
  un volumen inicializado, cambiar `POSTGRES_PASSWORD` no modifica por sí solo
  la contraseña de la cuenta existente.
- Si la contraseña contiene `$`, protégela de la interpolación de Compose (en
  un archivo `.env`, una comilla simple alrededor de todo el valor permite
  escribirla literalmente). No uses `docker compose config` sin `--quiet` al
  diagnosticar con secretos reales.

Después de corregir las variables, **reconstruye** los servicios sin eliminar
los volúmenes (`backend_media`, `postgres_data`):

```bash
docker compose up -d --build backend nginx
docker compose ps
curl -i https://microplasticos.duckdns.org/healthz/
curl -i -X OPTIONS 'https://microplasticos.duckdns.org/api/v1/auth/token/' \
  -H 'Origin: https://microplasticosveee.netlify.app' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: content-type'
```

La petición OPTIONS debe responder HTTP 200 e incluir
`Access-Control-Allow-Origin: https://microplasticosveee.netlify.app`.
Si persiste el 502, las líneas finales de los logs de `backend` y `nginx`
indicarán si es un problema de conexión, DNS interno, migraciones o inicio de
Gunicorn. No se soluciona añadiendo cabeceras CORS a una página 502.

### Crear un superusuario

Aplica las migraciones y ejecuta:

```bash
uv run python manage.py migrate
uv run python manage.py createsuperuser
```

El comando solicita usuario, correo, nombres, apellidos y contraseña. Asigna automáticamente el rol `ADMINISTRADOR` y los permisos `is_staff` e `is_superuser`; no debes introducir un ID de rol. Los usuarios creados mediante registro o la API administrativa no reciben permisos de superusuario por defecto.

## Documentación OpenAPI

- Swagger UI: `http://localhost:8000/api/docs/swagger/`
- ReDoc: `http://localhost:8000/api/docs/redoc/`
- Esquema: `http://localhost:8000/api/schema/`
- Archivo versionado: `docs/openapi.yaml`

En Swagger, pulsa **Authorize** e introduce `Bearer <access>` para consumir los endpoints protegidos.

## Endpoints principales

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/api/v1/auth/registro/` | Crea un investigador y devuelve sus tokens. |
| POST | `/api/v1/auth/token/` | Inicia sesión con `email` o `username` y `password`. |
| POST | `/api/v1/auth/token/refresh/` | Rota el refresco y devuelve un nuevo acceso. |
| GET | `/api/v1/auth/perfil/` | Devuelve el usuario autenticado. |
| POST | `/api/v1/auth/cerrar-sesion/` | Invalida el token de refresco. |
| GET/POST | `/api/v1/muestras/` | Lista o registra muestras. |
| GET/POST | `/api/v1/datasets-analisis/` | Lista lotes independientes DATASETM o crea uno para una muestra (`id_muestra`, `clave_lote`). |
| GET | `/api/v1/datasets-analisis/{id_dataset}/` | Detalle del lote con solo sus imágenes originales/anotadas y estados individuales. |
| GET | `/api/v1/datasets-analisis/{id_dataset}/reporte/pdf/` | PDF de todas las imágenes de un único lote DATASETM. |
| GET | `/api/v1/datasets-analisis/{id}/reporte/vista-previa/` | Presenta la misma plantilla del informe en HTML. |
| GET/POST | `/api/v1/analisis/` | Consulta el historial o ejecuta un análisis multipart. |
| GET | `/api/v1/analisis/{id}/` | Devuelve detalle, resumen, `id_dataset` y partículas. |
| GET | `/api/v1/analisis/{id}/reporte/` | Devuelve el reporte consolidado. |
| GET | `/api/v1/resultados/exportar/` | Exporta resultados CSV. |
| GET/POST | `/api/v1/admin/usuarios/` | Lista o crea cuentas; requiere rol administrador. |
| PATCH | `/api/v1/admin/usuarios/{id}/` | Edita rol, nombre o estado de una cuenta. |
| GET/POST | `/api/v1/admin/datasets/` | Lista o registra datasets YOLO en ZIP. |
| GET | `/api/v1/admin/modelos/` | Catálogo global de modelos YOLO listos para inferencia, incluido `predeterminado`. |
| PATCH | `/api/v1/admin/modelos/{modelo_id}/` | Edita nombre y versión sin cambiar el checkpoint ni los análisis anteriores. |
| POST | `/api/v1/admin/modelos/{modelo_id}/activar/` | Selecciona el modelo para las próximas inferencias. |
| POST | `/api/v1/admin/modelos/importar/` | Guarda un modelo `.pt` ya entrenado, con `nombre` opcional y `version`. No requiere datos de entrenamiento. |
| GET | `/api/v1/admin/datasets-analisis/` | Lista todos los datasets de análisis de todos los usuarios (solo administrador). |
| GET | `/api/v1/admin/datasets-analisis/{id}/` | Abre imágenes de un dataset de cualquier usuario (solo administrador). |
| GET/POST | `/api/v1/admin/entrenamientos/` | Consulta o lanza trabajos de reentrenamiento. |
| GET | `/api/v1/admin/entrenamientos/{id}/` | Consulta progreso, métricas y errores. |
| POST | `/api/v1/admin/entrenamientos/{id}/activar/` | Activa los pesos de un entrenamiento completado. |
| GET | `/api/v1/admin/modelo/` | Devuelve la configuración del modelo activo. |

Las respuestas de la API usan el envoltorio `{success, status, results}`; los listados también incluyen `count`, `next` y `previous`. Los listados de datasets de análisis admiten `page` (o `p`), `page_size` (por defecto 6, máximo 100), `codigo`, `punto_monitoreo`, `estado`, `fecha_desde`, `fecha_hasta` y, únicamente en administración, `usuario`.

**Catálogo de modelos listos para inferencia:** el checkpoint predeterminado se incorpora a la imagen Docker como `/app/modelos/best.pt` y se identifica mediante el ID `predeterminado`; los archivos importados mediante la web se almacenan en el volumen `/app/media/modelos/entrenados/` y se identifican mediante `importado-{id_entrenamiento}`. El catálogo los muestra y señala cuándo falta algún archivo. `GET /api/v1/admin/modelos/` informa `disponible`, `activo`, `nombre`, `version` y `origen`. Se pueden editar y seleccionar sin enviar imágenes etiquetadas, épocas ni ZIP de entrenamiento. Los endpoints anteriores de entrenamiento permanecen disponibles por compatibilidad, pero la nueva interfaz no los utiliza. Al modificar el nombre o la versión no se reescriben los informes históricos.

El catálogo añade una migración **`0009_configuracionmodelos_entrenamiento_nombre`**: guarda el nombre de cada importado y una configuración singleton para el nombre, la versión y la selección del modelo base. **La migración conserva como activo el modelo importado que ya estaba seleccionado**, sin borrar checkpoints ni archivos multimedia. Los workers Celery consultan esta selección en PostgreSQL y recargan los pesos al cambiar el modelo o su versión.

**Datasets de análisis y entrenamiento son diferentes:** cada `Muestra` puede agrupar varios lotes `DATASETM` de hasta 100 imágenes cada uno; los ZIP de entrenamiento YOLO son independientes. La validación del máximo por lote se realiza al subir cada imagen y no necesita migración. El resumen de datasets agrega estados y partículas en PostgreSQL sin descargar todos los análisis; su detalle devuelve las rutas de cada imagen anotada. Django usa Redis (DB 2, configurable mediante `REDIS_CACHE_URL`) para cachear estas consultas durante `DATASETS_ANALISIS_CACHE_SEGUNDOS` (20 segundos por defecto), con claves aisladas por usuario y administración. La caché se invalida al crear una muestra, subir imágenes y cambiar estados de Celery; si Redis no responde a la consulta de caché, los datos se recuperan desde PostgreSQL. React utiliza **TanStack Query** para deduplicación, caché de respuestas e invalidación y conserva Zustand para compatibilidad con estado del cliente.

**Administración de datasets de análisis:** la ruta `/admin/datasets-analisis` lista los lotes de **todos** los usuarios. Un administrador puede editar mediante `PATCH /api/v1/admin/datasets-analisis/<id>/` los campos `codigo`, `punto_monitoreo`, `fecha_colecta`, `latitud`, `longitud` y `observaciones`. Puede eliminar el lote completo mediante `DELETE` en la misma ruta; esto elimina su `Muestra`, los `Analisis` y `Particula` asociados, además de programar la limpieza segura de imágenes originales y anotadas después de confirmar la transacción. La operación es destructiva y se rechaza con HTTP 409 si aún hay análisis en cola o procesándose; no afecta los ZIP de entrenamiento ni los modelos YOLO. Solo el rol administrador puede utilizar estas operaciones. El frontend exige confirmación antes de borrar y actualiza los listados al terminar.

**Diagnóstico de imágenes del panel:** `ruta_imagen_original` apunta a `/media/analisis/originales/` y `ruta_imagen_segmentada` a `/media/analisis/segmentadas/`, normalmente en JPG con las detecciones dibujadas. Una respuesta HTTP 206 a un `Range: bytes=...` es normal y no demuestra fallo del archivo; si ambas vistas solicitan la misma URL `/originales/`, inspecciona el detalle `GET /api/v1/datasets-analisis/<id>/` y verifica que cada análisis completado tenga una `ruta_imagen_segmentada` diferente. El panel señala claramente si no existe o no se puede cargar la anotación, en lugar de presentarla como un segundo resultado.

**Interacción en el panel:** junto al botón «Ver N imágenes» está «Ver reporte», que consulta el detalle cuando es necesario y abre el reporte de los análisis completados. Una detección con valor **0** no es un error: se mantiene disponible su reporte, pero la vista «Con detecciones» de la miniatura está deshabilitada y se ve la imagen original. El contador de detecciones se destaca en negrita; los enlaces de descarga redundantes debajo de cada miniatura se retiraron.

**Editar la muestra antes del análisis:** desde `/cargar-imagenes` se regresa a `/nueva-muestra` con «Volver a datos». Si la muestra ya tiene un ID, sus metadatos siguen siendo editables y se guardan con `PATCH /api/v1/muestras/<id>/` en lugar de crear otro registro. `GET` en esa ruta permite recuperar los datos persistidos; ambos métodos exigen ser el usuario propietario. El flujo conserva el ID y los archivos seleccionados en el navegador. El botón «Hoy» en fecha de colecta utiliza la fecha civil de `America/Lima` (no UTC) para evitar cambios de día cerca de medianoche.

**Mapa de Google Maps para la ubicación de muestras:** la vista `/nueva-muestra` incorpora un selector de ubicación al configurar `VITE_GOOGLE_MAPS_API_KEY` en el frontend. El investigador puede señalar el punto en Google Maps; se completan las coordenadas y se intenta obtener el nombre del lugar mediante geocodificación inversa, manteniendo el campo editable por si la ubicación aproximada no identifica la estación de muestreo o el laboratorio. La navegación «Volver a datos» conserva esos datos y guarda por `PATCH` al mismo ID. No requiere migración de `Muestra`. Si la API no está configurada o Google rechaza la carga, el formulario manual sigue funcionando.

Para activar el mapa en **Netlify**, configurar la variable de entorno `VITE_GOOGLE_MAPS_API_KEY` (valor de clave de navegador creado en Google Cloud Console) desde **Site configuration → Environment variables**, con contexto `Production`, y volver a publicar el frontend; en desarrollo usar `frontend/.env.local` con `VITE_GOOGLE_MAPS_API_KEY=...`, nunca subirlo a Git. Para marcadores avanzados se recomienda crear un **Map ID** propio en Google Cloud y configurar también la variable opcional `VITE_GOOGLE_MAPS_MAP_ID`; si se omite, se usa `DEMO_MAP_ID` para pruebas. El ejemplo `frontend/.env.example` contiene solo los nombres de las variables, sin clave. Vite incorpora el valor al JavaScript enviado al navegador: **no es un secreto protegido por el backend**. La protección depende de restringir la clave en Google Cloud a **Website HTTP referrers**, por ejemplo `https://microplasticosveee.netlify.app/*` y los orígenes de desarrollo estrictamente necesarios; añadir restricciones de API **Maps JavaScript API** y **Geocoding API**. Habilitar facturación, límites de cuota y alertas de presupuesto en Google Cloud. Por prudencia, rotar la clave que fue compartida en una conversación antes de producción. Netlify incorpora en `public/_headers` los hosts de Google Maps al CSP report-only; para una futura CSP restrictiva se recomienda migrar a nonces. Sin despliegue del frontend no habrá cambios en la página pública.

**Producción:** publicar primero los cambios del repositorio backend y reconstruir/reiniciar `backend` y `celery_worker` en Dokploy conservando los volúmenes `backend_media`, `postgres_data` y `redis_data`; posteriormente publicar el repositorio `frontend` (independiente) para el build de Netlify. Verificar con un usuario y un administrador los listados y las rutas `/media/` de cada imagen. La agrupación de imágenes no necesita migración, **pero el nuevo catálogo de modelos SÍ exige aplicar la migración 0009**.

### Verificar los dos modelos en el VPS tras actualizar

Desde el directorio real del despliegue de Docker Compose en Dokploy, sin ejecutar `down -v`:

```bash
docker compose up -d --build backend celery_worker nginx
docker compose exec -T backend /app/.venv/bin/python manage.py showmigrations api
docker compose exec -T backend /app/.venv/bin/python manage.py shell -c "from apps.api.services.modelos import catalogo_modelos; print([(m['id'], m['nombre'], m['version'], m['activo'], m['disponible']) for m in catalogo_modelos()])"
docker compose exec -T backend ls -lh /app/modelos/best.pt
docker compose exec -T backend ls -lh /app/media/modelos/entrenados/
docker compose exec -T celery_worker ls -lh /app/modelos/best.pt
docker compose exec -T celery_worker ls -lh /app/media/modelos/entrenados/
```

Tras el reinicio del backend, `showmigrations api` debe incluir `[X] 0009_configuracionmodelos_entrenamiento_nombre`. El catálogo debería listar `predeterminado` y `importado-<id>`, con `disponible=True` cuando sus archivos estén accesibles. Se listan también registros de modelos históricos completados que posean pesos. Los comandos muestran metadatos del catálogo y nombres de archivos, no contraseñas. **La presencia de los dos archivos en el VPS solo puede certificarse ejecutando esta comprobación allí**.

En Netlify, publicar la aplicación React con `npm run build` y la regla `frontend/public/_redirects` (`/* /index.html 200`) para que los enlaces profundos `/panel`, `/historial`, `/reporte?ids=...`, `/admin/usuarios`, `/admin/datasets-analisis` y `/admin/modelos` funcionen después de recargar la página. El frontend usa **TanStack Router** para navegación real y TanStack Query para las consultas paginadas de datasets.

### Registro

```json
{
  "nombre_completo": "Josse Gallegos",
  "email": "josse@example.com",
  "password": "ClaveSegura2026!"
}
```

### Inicio de sesión

```json
{
  "email": "josse@example.com",
  "password": "ClaveSegura2026!"
}
```

### Crear un análisis

Petición `multipart/form-data`:

- `muestra_id` (o `muestra`): ID de una muestra del usuario.
- `imagen`: archivo JPEG, PNG o WebP.
- `canal_led`: opcional; por defecto `BLANCO`.

Con `ANALISIS_ASINCRONO=true`, el análisis se encola en Celery y puede responder HTTP 202 con estado `EN_COLA`; el cliente consulta `/api/v1/analisis/{id}/` hasta recibir `COMPLETADO` o `ERROR`. En modo síncrono, una respuesta 201 contiene el resultado y las URL de las imágenes.

## Configuración del modelo

| Variable | Valor inicial | Uso |
|---|---|---|
| `MODEL_PATH` | `modelos/best.pt` | Checkpoint de Ultralytics. |
| `MODEL_VERSION` | `yolo11m-mp-v1` | Versión registrada en cada análisis. |
| `MODEL_SHA256` | vacío | Si se define, verifica la integridad antes de cargar. |
| `MODEL_CONFIDENCE` | `0.25` | Umbral mínimo de confianza. |
| `MODEL_IMAGE_SIZE` | `640` | Tamaño de entrada de YOLO. |
| `MODEL_DEVICE` | `cpu` | Dispositivo de inferencia. |
| `UM_POR_PIXEL` | `1.0` | Calibración para convertir píxeles a micrómetros. |

Si el checkpoint entregado está extraído en `code/best.pt/best/`, se reconstruye con:

```bash
python scripts/empaquetar_modelo.py
```

### Alcance del modelo actual

El artefacto entregado es un modelo YOLO11 **de detección**, no de segmentación, y reconoce `fibra` y `fragmento`. Por eso `ruta_imagen_segmentada` contiene actualmente la imagen con las detecciones dibujadas, no una máscara de segmentación.

El modelo no clasifica el polímero: `clase_n2` y `confianza_n2` se devuelven como `null`. El color se estima a partir del recorte detectado. Área, perímetro, circularidad y convexidad se aproximan desde la caja delimitadora; para valores físicos representativos debe configurarse `UM_POR_PIXEL` con la calibración del microscopio. Una futura versión con segmentación y clasificadores N1–N4 puede reemplazar el servicio sin cambiar el contrato principal.

## Frontend integrado

Con el backend disponible en `http://localhost:8000`:

```bash
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 7100
```

El frontend usa `VITE_API_URL` si se define; en desarrollo, las rutas `/api` y `/media` se proxyfican a Django. Incluye registro/login, muestras, lotes de imágenes, reintentos, reportes, historial, CSV y administración.

## Lotes independientes de análisis (Plan B)

La muestra representa una recolección ambiental (ubicación, fecha y código).
Cada carga de imágenes crea **un nuevo DATASETM**, con clave `id_dataset` y
`id_muestra` como FK. Una misma muestra puede tener tantos lotes como cargas;
cada `ANALISIS` conserva `id_muestra` y tiene además `id_dataset`, mientras que
`PARTICULA` se relaciona con cada análisis.

Para un lote nuevo, primero se ejecuta:

```http
POST /api/v1/datasets-analisis/
Content-Type: application/json
Authorization: Bearer <access>

{"id_muestra": 42, "clave_lote": "89de50e4-33d9-4a04-bdf5-fd02c5bffb72"}
```

El backend devuelve `results.id_dataset`. El frontend lo guarda junto a la
sesión del lote, y en cada `POST /api/v1/analisis/` envía `muestra` junto a
`dataset_id`. La clave UUID es idempotente: reenviar la misma creación devuelve
el lote existente sin duplicarlo. Un cliente antiguo que suba una sola imagen
sin `dataset_id` obtiene un lote propio de una imagen.

La migración `0012_dataset_batch_links` **no borra** las tablas ni medios
anteriores. Vincula cada muestra histórica con un lote `Histórico · <código>`,
incluidas las muestras vacías, y asocia los análisis previos a ese lote. No se
pueden inferir cargas históricas separadas si antes no se guardaban sus IDs;
por eso el agrupador histórico es uno por muestra. Los vínculos legacy de
`IMAGEN` y `ENTRENAMIENTO` se preservan y sus datasets mantienen `id_muestra` NULL.

**Antes de desplegar:** hacer copia de PostgreSQL y del volumen `media`,
desplegar el backend con la migración antes del frontend. En Dokploy el CMD
actual aplica `manage.py migrate` al iniciar el contenedor. Comprobar después:

```sql
SELECT d.id_dataset, d.id_muestra, m.codigo, d.nombre,
       COUNT(a.id_analisis) AS imagenes_reales
FROM "DATASETM" d
JOIN "MUESTRA" m ON m.id_muestra = d.id_muestra
LEFT JOIN "ANALISIS" a ON a.id_dataset = d.id_dataset
GROUP BY d.id_dataset, d.id_muestra, m.codigo, d.nombre
ORDER BY d.id_dataset;
```

Para confirmar que no faltan relaciones:

```sql
SELECT COUNT(*) FROM "ANALISIS" WHERE id_dataset IS NULL;
```

## Informes PDF estandarizados

La exportación PDF **se genera en Django**, no mediante `window.print()` ni `Ctrl+P`.
La plantilla de diseño está en `apps/api/templates/api/reporte_pdf.html` y se
convierte a un PDF paginado tamaño A4 mediante `xhtml2pdf` (incluido en `uv.lock`).
Incluye datos de la muestra, KPIs, detecciones, imágenes anotadas cuando estén
disponibles, distribución de formas, cabecera y número de página. El CSV se
mantiene como exportación de datos independiente.

Las rutas canónicas requieren `Authorization: Bearer <access_token>`:

- `GET /api/v1/datasets-analisis/12/reporte/pdf/` descarga el PDF completo del
  dataset `id_dataset=12`, incluyendo **solo los análisis de ese lote**.
- `GET /api/v1/datasets-analisis/12/reporte/vista-previa/` entrega la plantilla
  HTML de ese mismo dataset para comprobar los estilos.

El usuario investigador solo puede exportar sus datasets de análisis y el
administrador también los de otros usuarios. No se construyen listas de IDs de
imágenes en el frontend; la relación `Muestra -> DATASETM -> Analisis -> Particula`
se recorre en Django. Los datasets ZIP históricos permanecen accesibles en el
endpoint legacy `/api/v1/admin/datasets/`, separados de los lotes. Las miniaturas se leen del
storage privado del servidor sin compartir enlaces ni credenciales en el PDF.

Las rutas anteriores `/resultados/exportar/pdf/?analisis_ids=...` y
`/resultados/exportar/vista-previa/?analisis_ids=...` permanecen temporalmente
por compatibilidad con clientes antiguos. Ahora también aceptan el encabezado
`Accept: application/pdf` sin causar HTTP 406: el PDF/HTML se sirve como
`HttpResponse` y los errores de DRF siguen siendo JSON.

Para validar sin PostgreSQL de producción:

```bash
uv run python manage.py test apps.api.test_export_pdf --settings=core.test_settings
```

## Pruebas

Suite aislada en SQLite:

```bash
uv run python manage.py test apps.api --settings=core.test_settings
```

Prueba de extremo a extremo de la API con el modelo real y `code/predicciones/prueba/LC C4.jpg`:

```bash
uv run python scripts/smoke_api_real.py
```

Pruebas del frontend y recorrido integral con backend y modelo reales:

```bash
cd frontend
npm run test
npm run lint
npm run build
npm run test:e2e
```

Para E2E se requieren el backend en el puerto 8000, la cuenta administrativa configurada en `e2e/integration.spec.ts` y los artefactos generados por `scripts/create_e2e_dataset.py`. El entrenamiento pesado no se ejecuta en la suite; su inicio y persistencia se prueban con el ejecutor simulado en las pruebas unitarias del backend.

Regenerar y validar OpenAPI:

```bash
uv run python manage.py spectacular --file docs/openapi.yaml --validate
```
