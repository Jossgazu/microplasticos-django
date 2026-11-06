# Práctica 9 · Endurecimiento de seguridad, regresión y carga del VPS

**Fecha del trabajo:** 6 de noviembre de 2026.  
**Proyecto:** `/django-microplasticos`, Django/DRF, Celery/Redis, PostgreSQL, Nginx/Traefik y React/Vite/Netlify.  
**Producción consultada:** https://microplasticos.duckdns.org y https://microplasticosveee.netlify.app.  
**ESTADO ESENCIAL:** se han **modificado y probado archivos del repositorio local**; **NO** se han publicado esos cambios en Dokploy ni en Netlify, ni se han alterado las muestras reales. Las vulnerabilidades comprobadas anteriormente en producción **no se pueden declarar corregidas allí** sin despliegue y retest. No se han ejecutado ataques de fuerza bruta ni escaneos activos sobre producción.

## 1. Resultados de carga más exigente en producción

Ensayos k6 v2.3.0, solo `GET /healthz/` (respuesta HTTP 200 y JSON `status:ok`), con pausa 1,5 s por iteración, timeout 5 s y aborto automático si fallos >=2 % o p95 >=3.000 ms (evaluación tras 10 s). No se simularon usuarios autenticados ni se ejecutó inferencia YOLO. Cada ensayo terminó con una verificación independiente HTTP 200.

| Perfil | Concurrencia configurada | Solicitudes | Errores | Media | p95 | Máxima | Req/s media |
|---|---|---:|---:|---:|---:|---:|---:|
| Stress60 controlado | Rampas 2 → 10 → 25 → 40 → 60 → 0 VU; 65 s | **967** | **0** | **431,32 ms** | **906,45 ms** | ≈1,44 s | **14,61** |
| Spike60 controlado | 2 → 60 VU en 2 s, mantener 12 s, volver a 2; 39 s | **353** | **0** | **≈1.140 ms** | **≈1.580 ms** | **≈1.890 ms** | **8,96** |

Comparación con los tres perfiles acotados anteriores, también reales: 5 VU constantes/30 s 120/120 HTTP 200 y p95 256,30 ms; subida a 25 VU 314/314 y p95 831,96 ms; pico 25 VU 215/215 y p95 825,03 ms.

**Interpretación científica:** hasta 60 VU en el healthcheck, el VPS siguió respondiendo, pero aumentó la latencia especialmente ante el pico brusco. **No** se midió capacidad de 60 inferencias simultáneas, saturación CPU/RAM, latencia de Celery, RPS de negocio ni estabilidad prolongada. Estas pruebas **NO establecen el máximo de capacidad del VPS**. El endpoint de salud también puede estar influido por cachés, red y ubicación del cliente. Para hallarlo es indispensable monitorizar el VPS en tiempo real y probar la cadena YOLO con datos controlados en staging.

**Evidencias:** `rendimiento/perfiles_60vu_produccion_k6.js`, `stress60_20261106_summary.json`, `stress60_20261106_points.json`, `stress60_20261106_console.txt`, `spike60_20261106_summary.json`, `spike60_20261106_points.json`, `spike60_20261106_console.txt`. Los archivos JSON contienen muestras y timestamps originales. Los perfiles antiguos están en `rendimiento/perfiles_load_stress_spike_k6.js` y sus archivos asociados.

### Ensayo de procesamiento real preparado, NO ejecutado en producción

Se creó `rendimiento/carga_yolo_solo_staging.k6.js`, que rechaza explícitamente los dominios conocidos de producción. En un staging aislado, crea análisis con una micrografía de test, observa HTTP 201/202 y consulta su estado hasta `COMPLETADO`/`ERROR`. Se acompaña de `rendimiento/monitoreo_vps_staging.sh`, que registra periódicamente `docker stats`, RAM, sistema de archivos y estado de contenedores. Requiere JWT de prueba, ID de muestra de test, imagen autorizada y servidor staging funcional. **No se atribuyen números de YOLO a este ensayo pendiente.**

## 2. Problema confirmado: medios enumerables y públicos

**Antes del cambio, comprobado en producción:** una solicitud `HEAD` sin JWT a una ruta física conocida de imagen original respondió HTTP 200, y los nombres de anotaciones seguían secuencias enteras como `analisis_76_anotada.jpg`. No hicimos enumeración masiva. La evidencia sí muestra que **conocer la URL era suficiente para consultar ese archivo**. Considerando que los análisis y muestras están asociados a investigadores, se trata como hallazgo prioritario de confidencialidad.

### Corrección implementada localmente

1. `apps/api/models.py`, `services/analisis.py` y migración `0010_...`: originales y anotaciones **nuevos** se guardan con **UUID aleatorio** y extensión validada. No se renombra ni elimina contenido histórico en disco; la migración actualiza `upload_to` solamente.
2. `core/urls.py` elimina el fallback público de Django `/media/<path>`. `docker/nginx.conf` devuelve **403** en `/media/` y solo sirve archivos por la ruta `internal` `/_private_media/` cuando Django lo autoriza y emite `X-Accel-Redirect`.
3. `apps/api/private_media.py` define los siguientes recursos opacos autenticados:
   - `GET /api/v1/private-media/analisis/<id>/original/`
   - `GET /api/v1/private-media/analisis/<id>/anotada/`
   - `GET /api/v1/private-media/datasets/<id>/archivo/`
   - `GET /api/v1/private-media/entrenamientos/<id>/modelo/`
4. El backend exige `Authorization: Bearer <access JWT>`, revisa propiedad real o rol `ADMINISTRADOR`, responde **401** a anónimos, **404** a otros investigadores (sin revelar existencia), y **404** a archivo no existente o ruta corrupta/traversal. También comprueba que el archivo físico permanezca dentro de `MEDIA_ROOT`.
5. `AnalisisSerializer`, listados/preview de datasets y serializadores de ZIP/modelos ahora retornan una **URL de API protegida**, nunca el nombre físico almacenado. `frontend/src/components/ImagenProtegida.tsx` obtiene la imagen con JWT mediante `fetch` y un Blob URL temporal que se revoca al desmontarse; `GrupoAnalisis` y `ReportePage` ya usan esa vista. El ZIP de `DatasetPage` se descarga también por `fetch` autenticado. No se escribe el token en la URL.

**Por qué UUID no basta:** aunque alguien descubriera un ID de análisis y adivinara la URL protegida, el servidor todavía debe verificar el usuario; el UUID solo reduce la capacidad de adivinar **nombres de archivos nuevos**. Los archivos históricos quedan protegidos incluso manteniendo su nombre interno. La prueba no demuestra resistencia absoluta a todos los ataques de enumeración ni abarca un pentest de almacenamiento.

## 3. Autenticación, cookies y Zustand

- **ANTES:** access y refresh JWT estaban en `localStorage`, accesible a cualquier JavaScript que lograra ejecutarse en el origen.
- **AHORA, código local:** `frontend/src/store/authSession.ts` usa **Zustand sin persistencia**; solo conserva access JWT y usuario en memoria. `guardarSesion` elimina almacenamiento legacy. No se entrega refresh JWT al JavaScript ni en JSON.
- Django emite `microplasticos_refresh` por `Set-Cookie` con `HttpOnly; Secure; SameSite=None; Path=/api/v1/auth/`, y rota/añade a blacklist los refresh anteriores. Registro/login devuelven JSON `{access,user}`; refresh devuelve `{access}`; logout revoca cookie. Recarga de SPA solicita nuevo access con cookie protegida.
- Las operaciones de registro, login, refresh y logout **exigen CSRF** y un origen permitido. `GET /api/v1/auth/csrf/` entrega token CSRF y cookie `Secure`, `HttpOnly`, `SameSite=None` en el entorno de producción; `X-CSRFToken` va en las operaciones POST.
- `CSRF_COOKIE_SECURE=True` y `SESSION_COOKIE_SECURE=True` en producción. La credencial de acceso aún reside en memoria JavaScript; **Zustand no impide la acción de un XSS** ni sustituye una CSP fuerte. Reduce persistencia y evita exponer el token de refresco a JS.

**Compatibilidad de despliegue a comprobar:** React y Django utilizan Netlify y DuckDNS en sitios distintos. Para que el refresh HttpOnly funcione incluso cuando el navegador bloquea cookies de terceros, se preparó `frontend/public/_redirects`: `/api/*` se reescribe con HTTP 200 a DuckDNS y la SPA utiliza `/api/v1` como mismo origen. Este contrato requiere **validar realmente** la propagación de `Set-Cookie`, `Origin`, CSRF y múltiples refrescos a través de Netlify tras publicar; no está demostrado por tests locales ni se garantiza compatible con todos los navegadores y configuraciones. Si no pasa, usar un dominio compartido bajo control propio o un proxy BFF dedicado.

## 4. Cabeceras y defensas de autenticación

| Cambio de código | Implementación | Verificación |
|---|---|---|
| HSTS | Backend usa `SECURE_HSTS_SECONDS` en producción, sin declarar preload ni incluir subdominios automáticamente. | Prueba local de respuesta Django segura; falta reescaneo público |
| Cookies CSRF y sesión | `Secure`, refresh `HttpOnly`; `SameSite=None` para integración entre orígenes/proxy. | Test dedicado de banderas y CSRF |
| CSP | `core/security.py` y `frontend/public/_headers` publican **Content-Security-Policy-Report-Only**, no bloqueante. | Se verificó presencia local; se requiere observar violaciones y luego activar política efectiva |
| Anti-clickjacking | `X-Frame-Options: DENY` y `frame-ancestors 'none'` en frontend, además de cabeceras backend. | Configuración preparada, falta revisar sitio publicado |
| Headers complementarios | `nosniff`, Referrer Policy, Permissions Policy, COOP. | `_headers` incluido en build |
| Rate limiting | Django limita registro **5/hora**, login **10/minuto**, refresh/logout **30/minuto**, emisión CSRF **60/minuto** (por la identidad/cliente que evalúa throttle). | Test local limita login a 2/min y verifica **429** en tercera solicitud |

Las cuotas de test se subieron **solo en** `core/test_settings.py` para que una suite de integración no se bloquee entre casos; los tests específicos sobre límites sustituyen sus cuotas dentro de su propio contexto. Antes de producción se debe comprobar `REMOTE_ADDR`/X-Forwarded-For y las reglas de Traefik para evitar que todos los usuarios parezcan tener la IP del proxy o que el origen de IP pueda falsificarse. Throttling de Django **no es mitigación suficiente para DDoS**.

El escaneo pasivo anterior ZAP 2.17.0 (frontend 3 categorías medias, backend 2) detectó CSP, SRI, clickjacking y controles HTTP ausentes. **No** se ha vuelto a escanear producción después de aplicar correcciones porque **todavía no se desplegaron**. SRI de los recursos externos y otros hallazgos siguen pendientes de análisis caso por caso; una respuesta sin alertas altas no prueba ausencia de vulnerabilidades.

## 5. Pruebas orientadas a SQL injection, XSS, CSRF, acceso horizontal

Todos los resultados siguientes corresponden al **código local** y a una base SQLite temporal; no son ataques enviados a usuarios ni datos reales en producción.

- **SQL injection (entradas inocuas):** `apps/api/test_security_inputs.py` envía a filtros ORM texto con `' OR 1=1 --`, `UNION SELECT` y una cadena similar a `DROP TABLE`. Las respuestas no ampliaron la visibilidad a otras muestras, no eliminaron la tabla y las búsquedas siguieron aplicando filtrado de propiedad. Esto valida **esas rutas**, no todas las futuras consultas SQL.
- **XSS (renderizado y contenido JSON):** la API almacena una cadena literal con `<script>` / `onerror` como metadato y la responde en JSON; `frontend/src/components/seguridad-renderizado.test.tsx` comprobó que React escapó el texto en `PageHeader`, sin crear nodos HTML. No se probaron todas las pantallas ni inyecciones basadas en DOM/terceros.
- **IDOR/BOLA:** para recursos privados, requests de otro usuario recibieron 404; anónimos, 401; propietarios/admin autorizado, 200. Se validó también la ruta de muestra de otro propietario.
- **Path traversal y medios:** nombres corruptos con `..` se rechazan, acceso directo `/media/` queda sin ruta Django y con bloqueo Nginx, archivos inexistentes devuelven 404; nuevos UUID son diferentes entre originales y anotadas.
- **CSRF, rotación JWT y throttling:** `apps/api/test_cookie_auth_security.py` utiliza `APIClient(enforce_csrf_checks=True)`, confirma 403 sin CSRF y con Origin no permitido, HttpOnly/Secure, revocación refresh con blacklist y 429 cuando la cuota es superada.

**IMPORTANTE:** estas pruebas no permiten afirmar «no existen inyecciones ni ningún ataque». No hubo fuzzing exhaustivo, auditoría autenticada con proxy de seguridad activo, pentest manual, SAST/SCA completo, pruebas de subida ZIP bomba o de checkpoints .pt maliciosos, pruebas de recuperación de contraseña ni ataque con usuarios reales. Importar un checkpoint de PyTorch de origen no confiable merece una revisión especializada de deserialización antes de permitir su carga.

## 6. Cobertura posterior a las correcciones (medición local)

Cobertura de **sentencias y ramas combinadas** para el backend, con `coverage.py`; pruebas Django aisladas en SQLite memoria, sin PostgreSQL de producción. Se agregaron pruebas de inferencia simulada, autenticación y medio privado:

| Área | Medición anterior 06/11 | Medición después de cambios | Lectura |
|---|---:|---:|---|
| Django global | 79,26 % | **88 %** | Subió, aun quedan ramas sin probar |
| Serializadores | 91 % | **92 %** | Casos nuevos de URL protegida |
| Modelos | 85 % | **85 %** | Mantiene brechas |
| Vistas API | 73 % | **76 %** | Mejora pequeña |
| Inferencia YOLO | 38 % | **97 %** | Nuevos tests aislados con mocks de modelo; **NO** equivale a validar mAP/F1 científicos |
| Entrenamiento | 53 % | **100 %** | Ramas cubiertas con pruebas aisladas y entrenamiento simulado; **NO** prueba calidad ni rendimiento de una ejecución real |
| Tareas Celery | 95 % | **95 %** | Prueba modo eager, no rendimiento del worker en VPS |
| Acceso a medios privados | módulo nuevo | **95 %** | Permisos/archivo ausente/legado/ZIP/modelo/recorrido |

La nueva suite añadió **17 pruebas específicas de entrenamiento**, con **139/139 tests Django aprobados, sin fallos ni errores**. El entrenamiento real NO fue ejecutado: se simularon las llamadas a YOLO y se ejercitaron validación ZIP/.pt, extracción temporal, callback de épocas, persistencia de best.pt, caso sin pesos y excepciones. Esto explica por qué 100 % de cobertura de ese módulo no implica funcionalidad o calidad real garantizada. `makemigrations --check --dry-run` y `nginx -t` fueron correctos. Se conserva el reporte de la revisión anterior en `cobertura/backend-private-media-coverage-summary.txt` y se archivan resultados finales adicionales de 139 tests. Si se añaden más casos tras este corte, generar un informe nuevo y actualizar explícitamente estas cifras.

Frontend: **20/20 Vitest correctos** (incluidas pruebas de renderizado XSS, nombres de imágenes privadas, CSRF y sesiones), `npm run lint` y `npm run build` sin fallos tras adaptar sesiones, medios y ZIP. La nueva medición V8 con `--coverage.all` muestra **6,77 % de líneas/sentencias** (antes 5,79 %), **57,08 % de ramas** y **40,80 % de funciones**. **Las páginas React siguen sin ser ejercitadas por la suite de cobertura unitaria**; las capturas Playwright previas no cuentan en ese porcentaje. Para mejorarlo: agregar React Testing Library/jsdom y tests de login/CSRF/refresh, administración, edición, procesamiento por lotes, estados de error, componentes de reporte; luego medir navegación E2E aparte.

**Regresión de navegación local Playwright:** tras instalar la versión faltante del navegador de Playwright, `npm run test:e2e -- e2e/landing.spec.ts` **1/1 aprobado**, con navegador headless, recorrido portada → metodología → formulario de acceso. Archivo `funcional/frontend-hardening-e2e.log`. **No** se ejecutó en esta prueba el login real, carga de micrografías ni el comportamiento de la cookie de Netlify en producción.

## 7. Validación de despliegue y reversión: NO ejecutar sin preparación

**Cambios incompatibles con el frontend antiguo:** antes el login/refresh entregaba refresh JWT en JSON y las imágenes eran URL públicas; ahora el token de refresh vive solo en HttpOnly y las imágenes requieren Bearer en fetch. **No conviene desplegar solo uno de los proyectos y asumir que el otro seguirá funcionando.**

Plan operativo recomendado, con mantenimiento o staging:

1. Asegurar backups verificados de `postgres_data`, `backend_media` y `redis_data`, además del código/config actual; comprobar espacio libre del VPS. **Nunca** ejecutar `docker compose down -v` ni eliminar archivos históricos.
2. Crear y probar staging con copia sanitizada de la configuración, aplicar migración **0010** (solo cambio de `upload_to`), verificar Nginx `nginx -t` y chequeos Django. La migración no mueve imágenes existentes.
3. Publicar backend + proxy Nginx + frontend coordinadamente; respetar orden de build y plan de rollback, sin sesiones activas de analistas durante el corte. Reiniciar servicios requeridos en Dokploy sin borrar volúmenes. Para compatibilidad total, preferir una ventana corta de mantenimiento.
4. **Repetir desde un navegador real**: GET /api/v1/auth/csrf/ a través de Netlify obtiene cookie y token, POST registro/login recibe Set-Cookie refresh HttpOnly, refresh tras recargar, logout y bloqueo del refresh previo, y acceso a imágenes desde panel/reporte, así como ZIP y .pt autorizados. Confirmar navegador con cookies de terceros bloqueadas.
5. Verificar que una URL antigua como `https://microplasticos.duckdns.org/media/analisis/segmentadas/analisis_76_anotada.jpg` responda **403 o 404** sin descargar contenido. Verificar que un usuario diferente no vea imágenes privadas de otro.
6. Correr ZAP pasivo otra vez, comparar hallazgos abiertos, probar política CSP en Report-Only sin romper Swagger o React, corregir violaciones y luego activar CSP exigible. Verificar que HSTS y atributos Secure efectivamente aparezcan tras Traefik y que no se expongan modelos ZIP/.pt por rutas directas.
7. Si algún paso falla, restaurar configuración/build previo de forma controlada sin borrar volúmenes; revisar que la migración 0010 sigue siendo compatible con nombres previos. No asegurar éxito del despliegue ni de las cookies sin prueba real.

**Dependencia de Netlify:** la regla HTTP 200 en `_redirects` opera como proxy/rewrite. El flujo de cookies de sesión debe verificarse en producción específicamente, no inferirse de que una solicitud GET funcione.

## 8. Evidencias y archivos relevantes

Las mediciones completas están bajo `qa/practica9/`:

- `rendimiento/`: perfiles k6 de 25/60 VU, logs, JSON por petición, script adicional YOLO solo staging y monitor VPS.
- `seguridad/informe_seguridad.md`: auditoría pasiva ZAP anterior, reglas por severidad y HTTP/TLS de producción.
- `cobertura/`: logs y reportes HTML/JSON detallados de Django y React, incluida la nueva suite **139/139** en `backend-training-tests.log`, `backend-training-coverage-summary.txt`, `backend-training-coverage.json` y los **20/20** tests frontend en `frontend-final-tests.log`.
- `INFORME_HARDENING_Y_CARGA_2026-11-06.md`: este documento, que distingue explícitamente pruebas reales del VPS, tests locales, cambios **no desplegados** y escenarios pendientes.

Las cifras de carga se obtuvieron realmente del VPS, las cifras de cobertura de un entorno de prueba aislado; **no se intercambian ni se extrapolan**.
