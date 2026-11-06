# Práctica 9 — verificación empírica del sistema de microplásticos

**Fecha de las nuevas mediciones:** 6 de noviembre de 2026 (zona de referencia: America/Lima).  
**Frontend público:** https://microplasticosveee.netlify.app/  
**Backend público:** https://microplasticos.duckdns.org/  
**Repositorio examinado:** `/django-microplasticos`. El estado local del repositorio y la versión efectivamente publicada pueden diferir.

## Fuentes y criterios

- *1. PROYECTO DE FIN DE CARRERA Guía de Prácticas*, práctica 9, páginas PDF 35–37 (páginas impresas 29–31).
- *1. PROYECTO DE FIN DE CARRERA Libro*, capítulo 3, unidad 1, páginas PDF 93–98 (páginas impresas 85–90).
- Referencia de requisitos del proyecto: `trabajo/practica9_capitulo_ix_overleaf.tex`, con trazabilidad de RF-01–13 y RNF-01–10 de la especificación original. No se confunde un caso relacionado con el cumplimiento efectivo del requisito.

**Precaución:** las cifras 97 % bajo 2 s, un hallazgo medio corregido y 78 % de cobertura impresas en el libro son ejemplos ajenos al proyecto; no se utilizaron como resultados propios.

## Nuevas ejecuciones en producción: caja negra y rendimiento

Se seleccionaron solo operaciones HTTP de lectura y navegación pública para no alterar datos de investigadores ni generar carga de inferencia YOLO en el VPS. La respuesta del healthcheck comprueba la ruta de salud y conectividad básica con la base de datos, **no** mide el tiempo de procesamiento de imágenes.

### k6: prueba breve, no destructiva

- Herramienta: k6 `v2.3.0`, binario disponible previamente en el repositorio del proyecto.
- Protocolo: **2 VU, 15 segundos**, GET `https://microplasticosveee.netlify.app/` y GET `https://microplasticos.duckdns.org/healthz/`; pausa de 1,5 s por iteración; 16 iteraciones.
- **32 solicitudes**, 32 HTTP 200, **0 errores**; duración promedio conjunta **196,18 ms**, p95 **270,82 ms**, máximo **399,19 ms**; ejecución con código de salida 0 y umbrales internos correctos.

| Destino | Solicitudes | HTTP 200 | Errores | Promedio | p95 | Máximo |
|---|---:|---:|---:|---:|---:|---:|
| Frontend, raíz | 16 | 16 | 0 | 144,23 ms | 287,37 ms | 399,19 ms |
| Backend, `/healthz/` | 16 | 16 | 0 | 248,15 ms | 269,06 ms | 275,68 ms |

La prueba carece de una meseta larga y del flujo de análisis autenticado. **No certifica capacidad máxima, percentiles bajo cargas sostenidas, inferencia YOLO ni RNF-01/RNF-02 originales**. Los p95 por endpoint se calcularon a partir de los puntos individuales exportados de k6; el p95 conjunto es el emitido directamente por k6. Interpretar con cautela los 16 elementos por grupo.

**Comparación con ejecuciones anteriores (05/11/2026; NO repetidas hoy):** dos rampas escalonadas sobre `GET /healthz/` registraron 180/180 solicitudes correctas (hasta 10 VU, promedio 238,11 ms, p95 295,72 ms) y 748/748 (hasta 30 VU, promedio 309,72 ms, p95 554,96 ms), conforme a `trabajo/practica9_verificacion/resultados/k6_resumen_1a10.json` y `k6_resumen_1a30.json`. **30 VU fue el máximo ensayado, no una capacidad demostrada del VPS**, y las rampas tampoco midieron YOLO.

**Evidencia:** `rendimiento/k6_publico_controlado.js`, `rendimiento/consola_20261106.txt`, `rendimiento/resumen_20261106.json`, `rendimiento/metricas_20261106.json`, `rendimiento/por_endpoint_20261106.json`.

### Playwright y respuestas HTTP en los dominios reales

Script sin credenciales: `frontend/scripts/auditoria_publica_practica9.mjs`.

| Casos | Objeto | Resultado |
|---|---|---|
| HTTP-01/02 | Portada Netlify y salud del backend | HTTP 200 / HTTP 200; aprobados |
| AUTH-01/02 | Perfil y listado de usuarios administrativos sin JWT | HTTP 401 / HTTP 401; aprobados |
| E2E-01/02 | Portada y botón «Cómo funciona» | Aprobados |
| E2E-03/04 | «Iniciar un análisis» sin sesión y ruta de registro | Formulario mostrado; aprobados |
| E2E-05/06/07 | Rutas `/panel`, `/admin/usuarios` y `/reporte?ids=123` sin sesión | Redirección a login; aprobados |

**Resultado:** 11 casos aprobados, 0 fallidos y 0 bloqueados; sin errores de solicitud detectados en el navegador durante este recorrido. Se guardaron JSON, salida de ejecución y capturas en `funcional/`. Son pruebas de la parte pública, **no** un recorrido autenticado de registro → creación de muestra → carga de imagen → análisis → reporte.

## Cobertura y pruebas del código local (NO cobertura instrumentada de producción)

La cobertura estática/dinámica requiere ejecutar tests con la instrumentación del código local. Estos resultados no demuestran que el commit desplegado en Netlify/Dokploy sea exactamente el mismo.

### Backend Django: coverage.py con ramas

- Suite: `python manage.py test apps.api --settings=core.test_settings` mediante Python del entorno local y `coverage.py 7.17.2`.
- Datos aislados con `core.test_settings.py`: **SQLite en memoria**, caché local, sin conexión a PostgreSQL de producción.
- **86 pruebas ejecutadas, 86 aprobadas, 0 fallos y 0 errores**.
- Cobertura global del conjunto de código de producción incluido: **79,26 %** (redondeado en reporte de consola: **79 %**), con instrumentación de ramas; **1.884 sentencias**, **316 sin cubrir**, **348 ramas**, **81 ramas parciales**. Este porcentaje combinado no equivale a afirmar que el modelo de IA tenga 79 % de cobertura.

| Módulo | Cobertura | Estado de atención |
|---|---:|---|
| `apps/api/serializers.py` | 91 % | Cobertura buena; ampliar casos límite |
| `apps/api/models.py` | 85 % | Cobertura razonable |
| `apps/api/views.py` | 73 % | Completar escenarios de error y permisos |
| `apps/api/services/inferencia.py` | **38 %** | **Brecha crítica de pruebas reales del motor YOLO** |
| `apps/api/services/entrenamiento.py` | **53 %** | Falta ejercitar rutas de entrenamiento |
| `apps/api/services/modelos.py` | 89 % | Rutas principales bien ejercitadas |
| `apps/api/services/datasets_analisis.py` | 95 % | Buena cobertura |
| `apps/api/tasks.py` | 95 % | Despacho Celery ejercitado; no valida worker real desplegado |
| `apps/api/services/historial.py` | 100 % | Líneas y ramas de módulo ejercitadas |

**Criterio de referencia RNF-07 (cobertura ≥70 %):** superado por este valor global local. El porcentaje anterior de 67 % corresponde a otra ejecución/corte; no debe seguirse presentando como cobertura vigente de esta suite. Evidencias en `cobertura/backend-*`.

### Frontend React: Vitest + coverage-v8

- **5 archivos de pruebas**, **16/16 pruebas aprobadas**.
- Cobertura total del código bajo `src/**/*.{ts,tsx}` con archivos no ejecutados incluidos: **5,79 % de líneas/sentencias**; **56,84 % de ramas**, **38,03 % de funciones**.
- Cobertura por archivos representativos: `src/lib/api.ts` 44,89 %, `src/lib/reporte.ts` 92,22 %, `src/lib/format.ts` 81,81 %, `src/store/datasetsAnalisis.ts` 91,89 %.
- Las pantallas `src/pages/*` aparecen en **0 %** en esta medición de unidad. Los recorridos Playwright no se instrumentaron para coverage-v8: su ejecución no eleva automáticamente este porcentaje.
- **ESLint:** `npm run lint`, código de salida 0. **TypeScript + build de Vite:** `npm run build` con destino aislado de artefactos, código de salida 0; 624 módulos transformados, compilación terminada en 12,15 s. Una advertencia por generar el build fuera de la carpeta del frontend no fue error del código.

**Interpretación:** la suite pasa, pero resulta insuficiente para garantizar ramas de componentes de página y flujos asíncronos en React; hace falta ampliar test unitarios/de integración de interfaz y medir E2E por separado.

## Seguridad dinámica y estática

### Evidencia previa (05/11/2026; no repetir como hallazgos nuevos)

Se conserva en `trabajo/practica9_verificacion/resultados/zap_alertas_publicables.csv` un inventario de **23 instancias de alertas de ZAP pasivo** sobre URLs públicas (**7 de riesgo medio, 9 bajo, 7 informativas**); ninguna alta registrada en ese inventario. Su estado original es **pendiente de revisión**. Una alerta del escáner no equivale a una explotación confirmada ni a vulnerabilidad corregida.

### Verificaciones actuales y escaneo pasivo

Se ejecutó **OWASP ZAP 2.17.0, baseline pasivo vía Docker**, usando un spider limitado a 1 minuto por sitio y sin active scan. Los informes actuales están en `seguridad/zap_frontend.{json,html,md}` y `seguridad/zap_backend.{json,html,md}`. Los conteos son **tipos/categorías de alertas**, no instancias repetidas:

| Sitio | Alta | Media | Baja | Informativa | Hallazgos medios |
|---|---:|---:|---:|---:|---|
| Frontend Netlify | 0 | **3** | 5 | 4 | CSP ausente; protección anti-clickjacking ausente; integridad de subrecursos no declarada |
| Backend Dokploy/Nginx | 0 | **2** | 9 | 4 | CSP ausente; integridad de subrecursos no declarada |

En **13 comprobaciones HTTP/TLS complementarias** (`seguridad/evidencia_pasiva.json`) se constataron redirecciones HTTP→HTTPS (`301` frontend, `308` backend), certificados válidos con negociación TLS 1.3, respuestas `401` para APIs privadas sin token y CORS restringido al origen Netlify probado. Hay controles positivos y debilidades por resolver:

- **SEG-01 — Acceso anónimo a archivo multimedia:** HEAD a una imagen de análisis conocida proporcionada por el propietario respondió `200` sin JWT. Si los datos de las muestras deben ser privados, es un **riesgo de confidencialidad** que requiere entrega autorizada o enlaces firmados. No se demostró enumeración de imágenes ni acceso a imágenes de otros usuarios.
- **SEG-02 — Cookie CSRF sin `Secure`:** comprobado sobre `/admin/login/`; falta revisar flags `CSRF_COOKIE_SECURE` y `SESSION_COOKIE_SECURE` para producción.
- **SEG-03 — HSTS faltante en backend:** `Strict-Transport-Security` ausente en las rutas consultadas, mientras Netlify sí presenta HSTS.
- **SEG-04 — JWT en `localStorage`:** riesgo arquitectónico por posible extracción si hubiera ejecución JavaScript maliciosa; no se demostró una vulnerabilidad XSS explotable.
- **SEG-05 — Falta de CSP/frame-ancestors frontend:** endurecer Netlify; ausencia de cabeceras no implica explotación demostrada.
- **SEG-06 — Rate limiting no identificado en capa Django:** posible protección perimetral no verificada. **No** se intentó fuerza bruta en producción.

**Estado:** estos hallazgos quedan abiertos para análisis/mitigación; no hay evidencia de que se hayan corregido y vuelto a escanear. ZAP pasivo no certifica la ausencia de inyección, fallos de autorización horizontal, XSS, fuga de secretos ni vulnerabilidades autenticadas. Puede haber falsos positivos o alertas informativas sin impacto real.

## Seguimiento contra la guía y el libro (Práctica 9)

| Requisito de la práctica | Estado verificable al corte de este informe |
|---|---|
| Plan de Pruebas estilo IEEE 829 (objetivo, alcance, técnicas, entorno, criterios y cronograma) | **Documentado** en `trabajo/practica9_capitulo_ix_overleaf.tex`; la aprobación del asesor sigue pendiente |
| Caja negra, caja blanca, unitarias e integración | **Ejecutadas parcialmente** con suites Django/React y HTTP público; varias rutas IA hacen uso de dobles/mocks |
| Casos de prueba con salidas esperadas/obtenidas | **Documentados** en el capítulo previo y en los JSON/logs actuales; falta actualizar los casos históricos a la revisión vigente |
| Trazabilidad RF/RNF de Fase 1 | **Existe matriz de 13 RF y 10 RNF**, pero la existencia del vínculo no acredita cumplimiento de cada requisito |
| Carga en el proceso más crítico | **Pendiente**: nueva prueba k6 y previas miden endpoints públicos/health; no inferencia YOLO de un usuario bajo concurrencia |
| Escaneo básico de vulnerabilidades | **ZAP pasivo ejecutado en ambos dominios** (0 alertas altas, 3/2 medias) y comprobaciones HTTP/TLS; falta triage, mitigación y reescaneo; no sustituye pentest completo ni prueba de autorizaciones por roles autenticados |
| Cobertura de código | **Medida de nuevo**: Django 79,26 %, React 5,79 %, con universos y métodos distintos |
| Validación de exactitud científica de IA | **Pendiente**: checkpoint activo verificado, dataset etiquetado independiente, F1, precisión, recall y conteo frente a referencia |
| Sesión de aceptación con usuario real y acta | **Pendiente**: no hay evidencia de una persona participante ni su conformidad real |
| Retroalimentación del asesor | **Pendiente** de registro real |

### Diferencia de alcance que impide declarar conformidad final

El capítulo de Práctica 9 ya identifica una diferencia entre requerimientos originales de Fase 1 (Android, Otsu, XGBoost, clasificación por niveles N1–N4) y la plataforma construida (React web, Django/YOLO de fibra/fragmento). **No se debe hacer pasar una detección visual de formas por identificación del tipo de polímero**. Hace falta formalizar el cambio de requisitos y criterios con el asesor antes de marcar todos los RF/RNF como cumplidos.

## Información y condiciones necesarias para cerrar los pendientes

1. **Un entorno de staging y una cuenta de prueba de investigador** (idealmente también una de administrador), con datos sintéticos autorizados, para registrar y ejecutar el flujo completo sin alterar historiales reales. No incorporar contraseñas en documentación ni compartirlas públicamente. Una cuenta dedicada en producción solo si el propietario autoriza las operaciones de escritura y las posteriores limpiezas.
2. **Micrografías etiquetadas independientes y su verdad terreno** (identificadores, conteos y clases esperadas), más identificación/hash del checkpoint desplegado, para validar F1, precisión, recall y error de conteo del modelo real.
3. **Umbrales no funcionales aceptados para el despliegue web** y mediciones de CPU/RAM del VPS, para comparar p95 y tasas de fallo del proceso YOLO autenticado bajo una carga razonable y controlada.
4. **Una sesión de aceptación con usuario real** para completar `trabajo/practica9_hoja_aceptacion_real.md` con sus propias observaciones y conformidad, seguida de revisión del asesor.

## Reproducción breve

Desde la raíz del proyecto, con los prerequisitos disponibles:

```powershell
$k6 = (Resolve-Path 'trabajo\practica9_verificacion\tools\k6\k6-v2.3.0-windows-amd64\k6.exe').Path
& $k6 run --summary-export 'qa\practica9\rendimiento\resumen_20261106.json' --out 'json=qa\practica9\rendimiento\metricas_20261106.json' 'qa\practica9\rendimiento\k6_publico_controlado.js'
node qa\practica9\rendimiento\resumir_metricas.mjs
cd frontend
node scripts/auditoria_publica_practica9.mjs
```

Para Django y Vitest, consultar los comandos y versiones efectivas archivados en `cobertura/`; la prueba Django usa `core.test_settings` y excluye bases de datos de producción.

**Alcance de conclusión:** se observaron suites locales satisfactorias y disponibilidad/rendimiento favorable de los endpoints públicos en una ventana corta. No hay base para declarar aún que el modelo científico, todos los requisitos originales y el flujo productivo autenticado estén validados o que la aceptación con usuario real esté aprobada.
