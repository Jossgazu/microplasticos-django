# Práctica 9 — Cobertura de pruebas ejecutada

Medición local realizada el **6 de noviembre de 2026** sobre el código disponible en el equipo, en el commit base `6e0ac5d`, con cambios de trabajo no confirmados en ambos proyectos. Estos porcentajes **no miden la instrumentación del despliegue en Netlify ni Dokploy**. No se usó la base de datos de producción.

## Resultado verificable

| Alcance | Suite | Aprobadas | Fallidas | Errores | Cobertura medida | Estado |
|---|---|---:|---:|---:|---|---|
| Backend Django | `manage.py test apps.api` | **86** | **0** | **0** | **79,26 %** combinado (líneas y ramas) | Correcto, código de salida 0 |
| Frontend React | Vitest | **16** en 5 archivos | **0** | **0** | **5,79 %** de líneas/sentencias | Correcto, código de salida 0 |

**Comprobaciones estáticas adicionales del frontend:** `npm run lint` finalizó con **código 0** y `npm run build` (`tsc -b` + Vite) también finalizó con **código 0**. Vite compiló **624 módulos** en **12,15 segundos** y guardó la compilación en `frontend-build/`, dentro de la carpeta de evidencias. La advertencia del directorio de salida fuera de la raíz del frontend no impidió compilar.

### Backend: detalle de coverage.py

- **1 884** sentencias, **1 568** ejecutadas, **316** no ejecutadas; **83,23 %** de sentencias cubiertas.
- **348** ramas, **201** ejecutadas, **147** no ejecutadas; **57,76 %** de ramas cubiertas.
- Porcentaje global que combina sentencias y ramas según coverage.py: **79,26 %** (el informe de terminal redondea a **79 %**).
- Duración de la suite: **15,847 segundos**. Se creó y eliminó la base temporal `file:memorydb_default?mode=memory&cache=shared` de SQLite para el alias `default`.

| Archivo/módulo | Cobertura global |
|---|---:|
| `apps/api/admin.py` | 100 % |
| `apps/api/apps.py` | 100 % |
| `apps/api/models.py` | 85 % |
| `apps/api/permissions.py` | 100 % |
| `apps/api/serializers.py` | 91 % |
| `apps/api/services/analisis.py` | 87 % |
| `apps/api/services/clases_yolo.py` | 81 % |
| `apps/api/services/datasets_analisis.py` | 95 % |
| `apps/api/services/entrenamiento.py` | **53 %** |
| `apps/api/services/historial.py` | 100 % |
| `apps/api/services/inferencia.py` | **38 %** |
| `apps/api/services/modelos.py` | 89 % |
| `apps/api/tasks.py` | 95 % |
| `apps/api/urls.py` | 100 % |
| `apps/api/views.py` | **73 %** |
| `core/asgi.py` | 0 % |
| `core/celery.py` | 100 % |
| `core/health.py` | 83 % |
| `core/settings.py` | 100 % |
| `core/urls.py` | 100 % |
| `core/wsgi.py` | 0 % |

Las líneas faltantes y ramas incompletas están detalladas en `backend-coverage-summary.txt`, `backend-coverage.json` y `backend-html/index.html`. El 100 % en archivos de configuración o importación no equivale a probar todos sus comportamientos en un despliegue real. Asimismo, la suite Django no invoca directamente los entrypoints WSGI/ASGI, lo cual explica su 0 % local.

### Frontend: detalle de Vitest y V8

- **5 archivos** de tests, **16 pruebas** correctas, duración total **11,40 segundos**.
- Cobertura de `src/**/*.{ts,tsx}` incluyendo **todos los archivos no ejecutados** con `--coverage.all`: **5,79 %** de sentencias y líneas, **56,84 %** de ramas y **38,03 %** de funciones.
- `src/pages/**`: **0 %** de líneas en todos los archivos listados.
- `src/lib/api.ts`: **44,89 %** de líneas; `src/lib/format.ts`: **81,81 %**; `src/lib/reporte.ts`: **92,22 %**; `src/store/datasetsAnalisis.ts`: **91,89 %**.
- El reporte incluye componentes `src/components/ui` y otras vistas no importadas por los tests. El porcentaje de ramas del proveedor V8 puede resultar poco intuitivo en archivos con cero líneas ejecutadas o sin ramas instrumentadas; la cobertura de líneas refleja mejor la amplitud de la suite actual.

Los tests E2E en `frontend/e2e/*.spec.ts` **no fueron ejecutados ni instrumentados** en esta medición de Vitest. Su existencia no se debe presentar como porcentaje adicional de cobertura. La suite actual verifica lógica en módulos específicos, pero no valida mediante cobertura el flujo completo de las pantallas.

## Entorno y alcance

- Host: Windows / PowerShell 5.1; Python **3.14.6**, Django **5.2**, coverage.py **7.17.2**.
- Node.js **v24.11.1**, npm **11.11.0**, Vitest **3.2.7**, `@vitest/coverage-v8` **3.2.7**.
- Aislamiento backend: `core.test_settings` fija `DATABASES.default` a **SQLite en memoria**, Celery en modo eager, caché `LocMemCache`; la suite no hizo consultas a PostgreSQL de producción.
- Las pruebas de integración del backend emplean dobles/mocks en operaciones de inferencia y fallos simulados del broker y caché. Los tracebacks de `ConnectionError` e `IntegrityError` en el log pertenecen a casos deliberados que **aprobaron**.
- No se modificó el código de la aplicación ni la configuración guardada del proyecto para ejecutar estos ensayos; `coverage` y `@vitest/coverage-v8` se instalaron **temporalmente en los entornos locales**, sin añadirlos a los manifiestos.
- Los cambios no confirmados presentes durante la ejecución afectan la reproducibilidad exacta desde el commit base; la evidencia representa ese estado del árbol de trabajo.

## Comandos reproducibles (desde la raíz del backend, PowerShell)

```powershell
uv pip install --python .venv/Scripts/python.exe coverage==7.17.2
$env:DJANGO_SETTINGS_MODULE = 'core.test_settings'
.\.venv\Scripts\python.exe -m coverage run --branch --data-file qa/practica9/cobertura/.coverage --source=apps.api,core --omit='*/test_*.py,*/tests.py,*/migrations/*,*/__init__.py,*/test_settings.py' manage.py test apps.api --settings=core.test_settings --verbosity 2
.\.venv\Scripts\python.exe -m coverage report --data-file qa/practica9/cobertura/.coverage -m
.\.venv\Scripts\python.exe -m coverage json --data-file qa/practica9/cobertura/.coverage --pretty-print -o qa/practica9/cobertura/backend-coverage.json
.\.venv\Scripts\python.exe -m coverage html --data-file qa/practica9/cobertura/.coverage -d qa/practica9/cobertura/backend-html

Push-Location frontend
npm install --no-save --no-package-lock --ignore-scripts @vitest/coverage-v8@3.2.7
.\node_modules\.bin\vitest.cmd run --coverage --coverage.provider=v8 --coverage.all --coverage.include='src/**/*.{ts,tsx}' --coverage.exclude='src/**/*.test.{ts,tsx}' --coverage.reportsDirectory='../qa/practica9/cobertura/frontend-html' --coverage.reporter=text --coverage.reporter=json --coverage.reporter=html --coverage.reportOnFailure
npm run lint
npm run build -- --outDir '../qa/practica9/cobertura/frontend-build'
Pop-Location
```

## Evidencias guardadas

- `backend-test.log`: ejecución detallada de cada prueba; `backend-exit-code.txt`: salida del proceso.
- `backend-coverage-summary.txt`: medición por módulo con ramas/líneas no cubiertas; `backend-coverage.json`: detalle estructurado; `backend-html/index.html`: visor HTML navegable; `.coverage`: datos originales de coverage.py.
- `frontend-test.log`: resultados de Vitest y porcentajes por archivo; `frontend-exit-code.txt`: salida del proceso; `frontend-html/index.html` y `frontend-html/coverage-final.json`: informes HTML y JSON.
- `frontend-lint.log` y `frontend-lint-exit-code.txt`: verificación ESLint; `frontend-build.log` y `frontend-build-exit-code.txt`: verificación TypeScript/Vite; `frontend-build/`: archivos compilados para verificación.

## Interpretación para la práctica

Las oportunidades más claras para ampliar pruebas son la inferencia real y sus rutas de error (`services/inferencia.py`, 38 %), la ejecución de entrenamiento (`services/entrenamiento.py`, 53 %), rutas de API que aún no se ejercitan (`views.py`, 73 %), y las páginas/estados/errores del frontend (`src/pages`, 0 %). Para verificar rendimiento, seguridad del despliegue o calidad del modelo YOLO se necesitan instrumentos y protocolos adicionales: estos porcentajes **solo indican código ejecutado durante las pruebas**, no rendimiento, seguridad ni precisión de detección.

## Actualización local: medios privados y pruebas aisladas (6 de noviembre de 2026)

Esta medición posterior incorpora el cierre del acceso público a imágenes, la autorización por JWT y pruebas adicionales de inferencia simulada. La suite Django completa ejecutó **122 pruebas, 122 correctas y 0 fallidas/errores** (10,928 s, código de salida 0), con SQLite en memoria. La cobertura combinada subió a **85 %** (`2 058` sentencias, `244` faltantes, `374` ramas, `79` ramas parciales). La inferencia `services/inferencia.py` llegó a **97 %**, `private_media.py` a **95 %**, `serializers.py` a **92 %**, `views.py` a **76 %**; entrenamiento permaneció en **53 %**. La suite utiliza mocks de predicción YOLO y no mide exactitud, GPU, rendimiento del VPS o detecciones reales.

| Archivo o medio | Ruta con JWT `Authorization: Bearer <access>` | Autorización |
|---|---|---|
| Original | `/api/v1/private-media/analisis/<id>/original/` | Propietario del análisis y muestra, o administrador |
| Anotada | `/api/v1/private-media/analisis/<id>/anotada/` | Propietario del análisis y muestra, o administrador |
| Dataset ZIP | `/api/v1/private-media/datasets/<id>/archivo/` | Propietario o administrador |
| Checkpoint `.pt` | `/api/v1/private-media/entrenamientos/<id>/modelo/` | Propietario o administrador |

Usuarios anónimos reciben **401**, usuarios ajenos **404** y archivos inexistentes **404**. Los nombres físicos permanecen únicamente en las columnas `FileField` de base de datos. Las URL serializadas contienen el identificador del registro y el tipo, nunca el nombre privado. Se conservan los nombres históricos sin migrarlos ni eliminarlos; los originales y las anotadas **nuevos** usan UUID mediante la migración Django `0010_alter_analisis_ruta_imagen_original_and_more.py`.

Nginx bloquea `/media/` con **403** y `/media` con **403**. Django ya no tiene fallback público (404). Las respuestas privadas autorizadas usan `X-Accel-Redirect` hacia `/_private_media/` de Nginx marcado `internal` o `FileResponse` si no hay proxy local. La configuración pasa `nginx -t` con la imagen `nginx:1.27-alpine`; la denegación HTTP en la instancia productiva requiere comprobación posterior al despliegue. Las rutas antiguas directas de imágenes de entrenamiento (`Imagen.ruta_archivo` dentro de `datasets/<id>/`) quedan intencionalmente inaccesibles desde `/media/` y no cuentan con endpoint de descarga público; los archivos permanecen almacenados.

Se verificó además la denegación **HTTP real contra un contenedor Nginx efímero local** (`nginx:1.27-alpine`, host `127.0.0.1:19876`): `/media/analisis/originales/historica.jpg` respondió **403**, `/media/datasets/archivos/historico.zip` respondió **403** y el intento directo a `/_private_media/analisis/originales/historica.jpg` respondió **404**. El contenedor de prueba fue detenido y eliminado después de verificar. Estas pruebas no consultaron las URLs productivas.

**Integración frontend:** un `<img src>` directo no adjunta `Authorization: Bearer`. Las imágenes protegidas deben cargarse mediante `fetch` autorizado y `URL.createObjectURL` para vista previa; los ZIP y `.pt` mediante el mismo mecanismo y descarga de Blob. Evitar publicar los tokens en parámetros de URL. Las rutas nuevas para ZIP/`.pt` mantienen las funciones de descarga para usuarios autorizados.

Ver `backend-private-media-tests.log`, `backend-private-media-exit-code.txt`, `backend-private-media-coverage-summary.txt`, `backend-private-media-coverage.json`, `backend-private-media-html/index.html` y `.coverage-private-media` para resultados de esta ejecución. `makemigrations --check --dry-run` y `manage.py check` finalizaron sin observaciones. **No se realizó despliegue ni prueba de carga agresiva contra producción**.

## Actualización: pruebas adicionales de entrenamiento (6 de noviembre de 2026)

Se añadió **exclusivamente el archivo de pruebas** `apps/api/test_entrenamiento_extra.py`, con **17 pruebas nuevas** que pasaron en su ejecución aislada (17/17). Abarcan validaciones de checkpoints `.pt` y datasets ZIP (estructura, límites, rutas inseguras, enlaces simbólicos, YAML, clases, corrupción), extracción temporal del dataset, normalización de `data.yaml` y eliminación de su campo `download`, redondeo de métricas, callback de progreso por época, persistencia de un archivo `best.pt` simulado, ausencia de ese archivo, fallo de carga y truncamiento de error, activación del catálogo y creación de hilo como mock.

La repetición **completa** de `manage.py test apps.api --settings=core.test_settings` con medición de ramas produjo **139 pruebas aprobadas, 0 fallidas, 0 errores**, en **13,115 s**, código de salida **0**. La suite usó exclusivamente una base SQLite de pruebas en memoria.

| Medición de coverage.py | Antes de ampliar entrenamiento | Después de ampliar entrenamiento |
|---|---:|---:|
| `services/entrenamiento.py` (sentencias + ramas) | 53 % | **100,00 %** |
| Sentencias de `services/entrenamiento.py` | — | **129/129** |
| Ramas de `services/entrenamiento.py` | — | **32/32** |
| Cobertura combinada de backend | 85 % | **88,1579 %** (88 % redondeado) |

En el backend completo se ejecutaron **1 874 de 2 058 sentencias** (**91,0593 %**) y **270 de 374 ramas** (**72,1925 %**); quedan **184 sentencias** y **104 ramas** sin cubrir. La inferencia `services/inferencia.py` se mantiene en **97 %**.

Para reproducir la medición en PowerShell desde la raíz del proyecto:

```powershell
$env:DJANGO_SETTINGS_MODULE = 'core.test_settings'
.\.venv\Scripts\python.exe -m coverage run --branch --data-file qa/practica9/cobertura/.coverage-training --source=apps.api,core --omit='*/test_*.py,*/tests.py,*/migrations/*,*/__init__.py,*/test_settings.py' manage.py test apps.api --settings=core.test_settings --verbosity 1
.\.venv\Scripts\python.exe -m coverage report --data-file qa/practica9/cobertura/.coverage-training -m
.\.venv\Scripts\python.exe -m coverage json --data-file qa/practica9/cobertura/.coverage-training --pretty-print -o qa/practica9/cobertura/backend-training-coverage.json
```

Evidencia de la ejecución: `backend-training-tests.log`, `backend-training-exit-code.txt`, `backend-training-coverage-summary.txt`, `backend-training-coverage.json` y `.coverage-training`. Se comprobó además `ruff check apps/api/test_entrenamiento_extra.py` (sin errores). Los rastros de `ConnectionError` o `IntegrityError` de algunos tests existentes corresponden a fallos **simulados e intencionales** que terminaron aprobados.

**Alcance de este 100 %:** representa el código de entrenamiento ejecutado por pruebas unitarias y de integración simuladas. Se sustituyó Ultralytics YOLO, no se hicieron épocas reales de entrenamiento, y los checkpoints y datasets utilizados eran archivos pequeños y controlados. No demuestra calidad del modelo, precisión de detección, uso correcto de GPU, duración de entrenamiento ni comportamiento bajo carga del VPS. Se necesitan pruebas reales independientes para esas propiedades.
