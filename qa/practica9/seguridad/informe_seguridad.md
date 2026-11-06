# Práctica 09 — Evaluación de seguridad de la aplicación desplegada

**Fecha:** 6 de noviembre de 2026, aproximadamente 16:45 (Perú, UTC-5).  
**Objetivos verificados:** https://microplasticosveee.netlify.app/ y https://microplasticos.duckdns.org/.  
**Tipo de evaluación:** revisión estática y verificaciones de seguridad pasivas en producción; solicitudes GET, HEAD y OPTIONS sin sesión, sin envío de credenciales.  
**Evidencias reproducibles:** [`comprobar_pasivo.py`](comprobar_pasivo.py), [`evidencia_pasiva.json`](evidencia_pasiva.json), [`zap_frontend.json`](zap_frontend.json) y [`zap_backend.json`](zap_backend.json). Los valores de cookies y tokens no se guardan en la evidencia pasiva.

## Alcance y limitaciones

Se inspeccionaron `core/settings.py`, `core/urls.py`, `docker/nginx.conf`, `docker-compose.yaml`, `apps/api/views.py`, `apps/api/serializers.py`, `apps/api/permissions.py`, `frontend/src/lib/api.ts` y `frontend/index.html`. El código inspeccionado es una copia local; los cambios hechos por otros agentes o un despliegue posterior podrían hacer que difiera de producción. Se validaron 13 respuestas HTTP y dos negociaciones TLS con verificación del certificado. No se ejecutaron pruebas de fuerza bruta, inyección, XSS, escalamiento de privilegios autenticado, suplantación, subida de archivos ni acciones destructivas.

La consulta de una imagen existente utilizó únicamente **HEAD** sobre una URL facilitada anteriormente por el propietario; no se descargó el contenido. Los resultados de seguridad se basan en lo observado y no equivalen a una certificación de ausencia de vulnerabilidades.

## Comprobaciones pasivas verificadas en producción

| Comprobación | Resultado real | Lectura |
|---|---|---|
| HTTP → HTTPS, frontend | `301`, `Location: https://microplasticosveee.netlify.app/` | Correcto |
| HTTP → HTTPS, backend | `308`, `Location: https://microplasticos.duckdns.org/healthz/` | Correcto |
| TLS y certificados | Ambos negociaron **TLS 1.3** (`TLS_AES_128_GCM_SHA256`), certificados verificados | Correcto en conexiones observadas; no se verificó lista completa de protocolos admitidos |
| Certificado backend | Vigente entre 3 nov. 2026 y 1 feb. 2027 (GMT) | Válido en la prueba |
| Certificado frontend | Vigente entre 16 feb. 2026 y 19 mar. 2027 (GMT) | Válido en la prueba |
| `GET /healthz/` | `200` | Endpoint público de disponibilidad |
| `GET /api/v1/muestras/` sin token | `401`, `WWW-Authenticate: Bearer` | Autenticación exigida |
| `GET /api/v1/admin/usuarios/` sin token | `401`, `WWW-Authenticate: Bearer` | Autenticación exigida; rol administrador aún no validado con un usuario autenticado |
| CORS desde Netlify (GET y preflight OPTIONS) | `Access-Control-Allow-Origin: https://microplasticosveee.netlify.app` | Origen legítimo permitido |
| CORS desde `https://evil.example` (GET y preflight OPTIONS) | No se envía `Access-Control-Allow-Origin` | El navegador no habilita lectura CORS a ese origen. `OPTIONS 200` **no significa** autorización CORS |
| `HEAD /api/schema/` anónimo | `200` | Esquema OpenAPI público; exposición informativa, revisar si es intencionada |
| `HEAD /media/analisis/originales/LL_C13.png` anónimo | `200`, `Content-Type: image/png` | Archivo existente disponible sin autenticación |
| `GET /admin/login/` | `200`; cookie CSRF `SameSite=Lax`, **sin `Secure`** | Requiere corrección de flags en producción |
| HSTS frontend | `Strict-Transport-Security: max-age=31536000; includeSubDomains; preload` | Presente |
| HSTS backend | Cabecera ausente en `/healthz/`, `/admin/login/` y rutas API observadas | Requiere configuración |
| Cabeceras backend | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin` | Controles presentes en respuestas dinámicas |
| Encabezados frontend | No se observaron `Content-Security-Policy`, `X-Frame-Options`, `Permissions-Policy` en `/` | Falta defensa adicional contra inyección de contenido y embebido |
| URL inexistente backend | `404` genérico, 179 bytes; sin listado de rutas o mensaje de DEBUG | No se observó exposición de página DEBUG en esta comprobación |

### Hallazgos con severidad y estado

**SEG-01 — Acceso anónimo a imágenes de análisis (`/media/`)**  
**Severidad: MEDIA, condicionada a que las muestras deban ser privadas; ALTA si la confidencialidad es un requisito. Estado: comprobado, pendiente de definición/corrección.**  
Evidencia: `HEAD https://microplasticos.duckdns.org/media/analisis/originales/LL_C13.png` sin cabecera Authorization respondió `200`. `docker/nginx.conf` publica `/media/` con `alias` sin comprobación de permisos; `core/urls.py` contiene además una ruta alternativa de servicio directo de archivos. Las respuestas JSON de muestras/análisis requieren JWT, pero el acceso a archivos conocidos no lo exige. No se comprobó enumeración ni lectura de muestras ajenas. **Acción:** confirmar política de privacidad; si el contenido es privado, habilitar entrega autorizada (Nginx `X-Accel-Redirect` tras validar usuario o URLs firmadas de corta duración) y eliminar el acceso público directo.

**SEG-02 — Cookie CSRF sin atributo `Secure`**  
**Severidad: MEDIA. Estado: comprobado, pendiente de corrección.**  
Evidencia: cookie `csrftoken` de `GET /admin/login/` tiene `Secure=false`, `SameSite=Lax`. En `core/settings.py` no se define `CSRF_COOKIE_SECURE` (valor por defecto: `False`); tampoco se configura `SESSION_COOKIE_SECURE`. Una cookie sin `Secure` puede transmitirse por HTTP en condiciones que lo permitan, incluso si la aplicación redirige a HTTPS. **Acción:** `CSRF_COOKIE_SECURE=True` y `SESSION_COOKIE_SECURE=True` para producción; verificar de nuevo ambas cookies. No se probó la cookie de sesión porque no se inició sesión.

**SEG-03 — Ausencia de HSTS en backend**  
**Severidad: BAJA–MEDIA. Estado: comprobado, pendiente de corrección.**  
Evidencia: respuestas HTTPS del backend sin `Strict-Transport-Security`; frontend sí tiene HSTS. En código no se define `SECURE_HSTS_SECONDS`. La redirección HTTP a HTTPS funciona, pero HSTS aporta protección para visitas posteriores. **Acción:** configurar HSTS para el host backend (por ejemplo `SECURE_HSTS_SECONDS=31536000` tras validar que siempre se usa HTTPS), inicialmente con un plazo corto en el despliegue de prueba y luego aumentarlo. No aplicar `preload` sin analizar los requisitos del dominio.

**SEG-04 — Tokens JWT, incluido refresh, almacenados en `localStorage`**  
**Severidad: MEDIA (riesgo arquitectónico, sin explotación confirmada). Estado: identificado en código.**  
Evidencia: `frontend/src/lib/api.ts`, `leerSesion()` y `guardarSesion()` (aproximadamente líneas 199–218), guardan `access`, `refresh` y usuario mediante `window.localStorage`. Si una inyección de JavaScript ocurriera, el código malicioso podría leer los tokens. **Acción:** añadir CSP estricta, evitar inyecciones en el frontend y valorar diseño de access token en memoria con refresh en cookie HttpOnly/Secure/SameSite y protección CSRF; requiere planificar el flujo de renovación.

**SEG-05 — Política CSP y protección contra embebido ausentes en frontend**  
**Severidad: MEDIA (ZAP: CSP y anti-clickjacking). Estado: comprobado.**  
Evidencia: respuesta `GET https://microplasticosveee.netlify.app/` no presenta `Content-Security-Policy` ni `X-Frame-Options`, y no se detectó política equivalente `frame-ancestors`. **Acción:** implementar CSP gradual (primero `Content-Security-Policy-Report-Only`) y definir `frame-ancestors 'none'` o `'self'` según el producto; revisar fuentes permitidas como Google Fonts, recursos estáticos y llamadas API. Esto no prueba que exista XSS ni clickjacking explotable.

**SEG-06 — Ausencia de limitación de intentos visible en la capa Django**  
**Severidad: POR CONFIRMAR (potencial MEDIA). Estado: revisión de código, no probado en vivo.**  
Evidencia: `core/settings.py` no define `DEFAULT_THROTTLE_CLASSES` y `RegistroView`, `TokenObtainView` y `TokenRefreshView` tienen `AllowAny` sin `throttle_classes` propio. Puede existir protección en Traefik/u otro perímetro que no se ve desde el repositorio. **Acción:** revisar reglas del proxy y habilitar limitación adecuada de login, registro y refresh, con métricas de bloqueos; no se hicieron múltiples intentos de autenticación en producción.

**SEG-07 — Esquema OpenAPI accesible sin sesión**  
**Severidad: INFORMATIVA. Estado: comprobado, decidir si es intencional.**  
Evidencia: `HEAD /api/schema/` -> `200`. La documentación de endpoints por sí sola no constituye vulnerabilidad; si la política requiere ocultar documentación en producción, limitar acceso de `drf-spectacular`.

## Controles positivos y pendientes de prueba

- **Verificados:** HTTPS con redirección, certificados válidos, negociación TLS 1.3, control de acceso anónimo en dos APIs privadas, CORS sin wildcard en los orígenes probados, cookies con SameSite=Lax, protecciones de encuadre y tipo de contenido en el backend.
- **Pendientes:** autorización horizontal entre cuentas (IDOR), validación de permisos de administrador con usuario autenticado, ciclo de JWT (revocación y expiración), seguridad de cargas de imágenes y modelos en entorno controlado, cabeceras después de login, defensa real ante ataques XSS, limitación de intentos en el proxy. Su estado es **no evaluado**, nunca «aprobado».

## Reproducción

Desde la raíz del repositorio, en Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe qa/practica9/seguridad/comprobar_pasivo.py
```

El script ejecuta 13 consultas GET/HEAD/OPTIONS sin autenticar, comprueba dos certificados con `ssl.create_default_context()` y reemplaza los valores de cookies por la presencia o ausencia de atributos. Genera `evidencia_pasiva.json` con fecha UTC. No se debe presentar ese resultado como una evaluación activa de vulnerabilidades o una prueba de autorización entre usuarios.

## OWASP ZAP — Baseline pasivo ejecutado el 06/11/2026

**Herramienta real:** OWASP ZAP **2.17.0**, imagen Docker `ghcr.io/zaproxy/zaproxy:stable` (digest durante descarga: `sha256:9624669db72f54d86c4b46a7064518bd9bf79d8c61a4c31befa9923489f328af`). Se usó `zap-baseline.py` con rastreo tradicional limitado a **1 minuto por objetivo**, espera máxima `-T 3`, sin escaneo activo, sin autenticación y sin spider AJAX. El escáner recorrió páginas GET visibles desde cada objetivo. `-I` permite que las alertas de advertencia no produzcan un código de fallo de proceso; no cambia el contenido de las alertas.

| Métrica ZAP | Frontend Netlify | Backend Django |
|---|---:|---:|
| Rutas/puntos descubiertos según ZAP | 5 | 7 |
| Alertas **Altas** | **0** | **0** |
| Alertas **Medias** | **3** | **2** |
| Alertas **Bajas** | **5** | **9** |
| Alertas **Informativas** | **4** | **4** |
| Total de categorías de alerta distintas | **12** | **15** |
| Reglas `WARN-NEW` informadas por consola | 10 | 13 |
| Reglas `FAIL-NEW` informadas por consola | 0 | 0 |
| Reglas `PASS` informadas por consola | 58 | 55 |

Los **totales son categorías/reglas de alertas**, no número de vulnerabilidades confirmadas, usuarios afectados ni porcentaje de cobertura. Las categorías se pueden repetir en diferentes URLs; por ejemplo, la falta de CSP figura en 3 respuestas frontend y 5 backend. El total `PASS` refleja reglas del escáner y **no** representa un porcentaje de seguridad.

**Alertas medias identificadas:**

- **Frontend:** CSP ausente (regla 10038, 3 instancias); cabecera anti-clickjacking ausente (10020, 2); falta de Subresource Integrity en dependencias cargadas (90003, 3).
- **Backend:** CSP ausente (10038, 5 instancias); falta de Subresource Integrity (90003, 3; relevante para dependencias de Swagger/documentación).

**Alertas bajas adicionales:** frontend sin `X-Content-Type-Options` en varios recursos, `Permissions-Policy` y políticas de aislamiento entre orígenes; backend sin HSTS, cookie CSRF sin `Secure`, cookie CSRF sin `HttpOnly`, divulgación de versión `Server: nginx/1.27.5`, scripts de terceros en Swagger y políticas de aislamiento/origen. La alerta sobre `HttpOnly` de la cookie **CSRF** requiere interpretación: Django permite legítimamente su lectura por JavaScript según el flujo de CSRF; no implica por sí sola compromiso de sesión. La exposición de la versión tampoco prueba una vulnerabilidad explotable.

**Alertas informativas:** aplicación web moderna, revisión de cache control, contenido cacheable, lectura desde caché y reconocimiento de gestión de sesión. La caché de recursos estáticos de la SPA es esperable; estos rótulos no significan una vulnerabilidad por sí mismos.

**Limitación del escaneo backend:** ZAP informó `Job spider error accessing URL https://microplasticos.duckdns.org/ status code returned : 404 expected 200`. El objetivo inicial fue `/api/docs/swagger/`, pero el plan automático `zap.yaml` generado por ZAP configuró el spider sobre `/`, que realmente devuelve 404. Las 7 rutas contadas reflejan únicamente lo que descubrió; no se inspeccionaron endpoints autenticados ni todos los caminos de React. **0 alertas altas en esta línea base no demuestra 0 vulnerabilidades altas en el sistema.**

**Comandos ejecutados (PowerShell, desde raíz de repositorio):**

```powershell
$qa_dir = (Resolve-Path qa/practica9/seguridad).Path
docker run --rm --mount "type=bind,source=$qa_dir,target=/zap/wrk" ghcr.io/zaproxy/zaproxy:stable zap-baseline.py -t https://microplasticosveee.netlify.app/ -m 1 -T 3 -I -s -r zap_frontend.html -J zap_frontend.json -w zap_frontend.md
docker run --rm --mount "type=bind,source=$qa_dir,target=/zap/wrk" ghcr.io/zaproxy/zaproxy:stable zap-baseline.py -t https://microplasticos.duckdns.org/api/docs/swagger/ -m 1 -T 3 -I -s -r zap_backend.html -J zap_backend.json -w zap_backend.md
```

Los informes originales completos están en [`zap_frontend.html`](zap_frontend.html), [`zap_frontend.json`](zap_frontend.json), [`zap_frontend.md`](zap_frontend.md), [`zap_backend.html`](zap_backend.html), [`zap_backend.json`](zap_backend.json) y [`zap_backend.md`](zap_backend.md). Se conservaron sin modificar para que se puedan citar las reglas concretas y las URL comprobadas.
