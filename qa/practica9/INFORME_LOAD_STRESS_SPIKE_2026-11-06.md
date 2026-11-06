# Práctica 9 — Load, Stress, Spike, seguridad y cobertura

**Ejecución:** 6 de noviembre de 2026, 16:59–17:01, Perú (UTC−5).
**Objetivo:** https://microplasticos.duckdns.org/healthz/
**Herramienta:** k6 2.3.0; medición sobre el servidor público, no sobre un servidor simulado.

## 1. Protocolo controlado y alcance

- **Load:** 5 usuarios virtuales (VU) constantes por 30 segundos.
- **Stress controlado:** crecimiento escalonado desde 1 hasta un objetivo de 25 VU durante 41 segundos, después retirada.
- **Spike controlado:** inicio con 2 VU, salto a un objetivo de 25 VU en un segundo, 10 segundos en el pico y regreso a 2 VU, para un total de 29 segundos.
- Una solicitud GET /healthz/ por iteración, seguida de pausa de 1 segundo. Time-out individual de 5 segundos.
- Cada solicitud debía responder HTTP 200 e incluir status ok. Umbrales operativos: fallos inferiores al 2 %, comprobaciones correctas mayores al 98 % y p95 menor a 2.000 ms.
- Antes y después de cada perfil se comprobó disponibilidad del backend; tras cada uno se obtuvo HTTP 200.

**Límite importante:** los perfiles ejercitan la ruta de salud, que consulta la disponibilidad del backend y la base de datos. **No ejecutan inferencia YOLO, no prueban carga de imágenes, no miden Celery ni calculan la capacidad máxima del VPS.** En producción se evitó llegar deliberadamente al fallo y no se hicieron escrituras. No contamos con telemetría de CPU/RAM del VPS.

## 2. Resultados reales de k6

| Métrica | Load | Stress controlado | Spike controlado |
|---|---:|---:|---:|
| VU máximo configurado | 5 | 25 | 25 |
| Duración configurada | 30 s | 41 s | 29 s |
| Solicitudes realizadas | 120 | 314 | 215 |
| Comprobaciones correctas | 120 | 314 | 215 |
| Fallos HTTP | 0 | 0 | 0 |
| Tasa global promedio | 3,952 req/s | 7,438 req/s | 7,399 req/s |
| Tiempo medio | 233,10 ms | 405,55 ms | 453,16 ms |
| Mediana | 229,64 ms | 324,35 ms | 395,23 ms |
| **p95** | **256,30 ms** | **831,96 ms** | **825,03 ms** |
| Máximo observado | 326,66 ms | 1.355,21 ms | 936,19 ms |
| Estado de umbrales k6 | Aprobados | Aprobados | Aprobados |
| Estado HTTP posterior | 200 | 200 | 200 |

En los archivos de consola el redondeo puede variar 0,01 ms respecto de los resúmenes JSON. Los valores de esta tabla son resultado de analizar los archivos *_summary.json del propio k6; no son cifras estimadas.

**Comportamiento durante el spike:** agrupando puntos de HTTP individuales por franjas aproximadas relativas a la primera respuesta: antes del pico 10/10 HTTP 200 y p95 307,17 ms; durante pico/transiciones 190/190 HTTP 200 y p95 828,52 ms; recuperación/descenso 15/15 HTTP 200 y p95 391,69 ms. La separación temporal es aproximada, no una delimitación exacta del instante de cambio de usuarios. La latencia bajó tras retirar carga y el healthcheck posterior respondió 200.

**Interpretación:** con estas cargas y este endpoint, la latencia aumentó con concurrencia, pero no hubo fallos ni caída observada. No puede afirmarse que el servidor procese 25 imágenes YOLO simultáneamente ni que 25 sea su límite o capacidad de usuarios reales.

## 3. Hallazgos de seguridad de la evaluación pasiva del 06/11/2026

La línea base pasiva OWASP ZAP 2.17.0 registró: **frontend 0 altas, 3 medias, 5 bajas, 4 informativas**; **backend 0 altas, 2 medias, 9 bajas, 4 informativas**. Son categorías de alerta, no vulnerabilidades explotadas.

| Hallazgo | Evidencia y riesgo | Estado |
|---|---|---|
| Acceso a medios sin autorización | HEAD anónimo a una imagen original conocida en /media/ -> HTTP 200. Si las imágenes deben ser privadas, acceso directo con el enlace representa riesgo de confidencialidad. | Confirmado en URL concreta; pendiente de política y corrección |
| Cookie CSRF sin Secure | GET /admin/login/ configuró csrftoken sin flag Secure. | Confirmado, pendiente |
| HSTS ausente en backend | No se devolvió Strict-Transport-Security en las rutas probadas. | Confirmado, pendiente |
| JWT access y refresh en localStorage | Lectura del frontend indica que código JavaScript puede recuperar tokens; riesgo si aparece XSS. | Confirmación en código; XSS no probado |
| CSP ausente | OWASP ZAP registró ausencia de Content-Security-Policy en páginas frontend y backend. | Alerta media, pendiente |
| Protección anti-clickjacking faltante | Frontend sin frame-ancestors y X-Frame-Options comprobados. | Alerta media, pendiente |
| SRI faltante en recursos externos | Regla ZAP 90003 de ausencia de Subresource Integrity. | Alerta media, por revisar |
| Limitación de intentos de login | No se identificó throttling Django. No se conocen reglas completas de Traefik. | Riesgo por confirmar, no ensayado en producción |

Controles correctos observados: redirección HTTP a HTTPS, certificados válidos, TLS 1.3 negociado, endpoints privados HTTP 401 sin token y CORS sin autorización indiscriminada de orígenes. No se realizó pentest activo ni se demostró inyección SQL, XSS explotable o robo de tokens.

**Prioridades:** definir y aplicar acceso autorizado a imágenes privadas; habilitar cookies Secure; configurar HSTS; revisar seguridad de JWT; implementar CSP y frame-ancestors sin romper la aplicación; revisar rate limiting de autenticación; validar cada corrección con un nuevo escaneo. Detalles en qa/practica9/seguridad/informe_seguridad.md.

## 4. Qué es cobertura de pruebas

La cobertura indica cuánto código se ejecutó durante una suite automatizada, no cuán seguro es ni la exactitud científica de YOLO.

- **Líneas/sentencias:** porción de instrucciones ejercitadas. En Django se ejecutaron 1.568 de 1.884 sentencias, equivalente a **83,23 %**.
- **Ramas:** alternativas de decisiones que se recorren, por ejemplo imagen válida frente a imagen inválida. Se alcanzaron 201 de 348 ramas, equivalentes al **57,76 %**.
- **Cobertura combinada coverage.py:** **79,26 %** del backend; 86/86 pruebas Django aprobadas en entorno local con SQLite en memoria.
- **Por módulos:** inferencia YOLO **38 %**, entrenamiento **53 %**, vistas API **73 %**, serializadores **91 %**, Celery tasks **95 %**. La inferencia necesita pruebas con entradas reales y rutas de error, además de mocks.
- **Frontend:** **5,79 % de cobertura de líneas** en Vitest, pese a 16/16 pruebas aprobadas. Las páginas no fueron instrumentadas en esa suite; los E2E Playwright no incrementan ese porcentaje. 5,79 % no significa que 94,21 % esté mal, sino que no fue ejercitado bajo ese tipo de medición.

Fuente: qa/practica9/cobertura/README.md. La cobertura corresponde al código local evaluado y no a la versión publicada instrumentada.

## 5. Evidencias y reproducción

En qa/practica9/rendimiento/ se guardaron:

- perfiles_load_stress_spike_k6.js — fuente de escenarios k6.
- load_20261106_summary.json, stress_20261106_summary.json, spike_20261106_summary.json — resúmenes originales.
- Archivos *_points.json — métricas por solicitud.
- Archivos *_console.txt — salida k6 y códigos de éxito.
- comparacion_perfiles_20261106.json — cuadro generado a partir de esos resúmenes.
- analizar_perfiles_20261106.mjs — script para regenerar el cuadro y la clasificación aproximada de fases.

Ejecutar en PowerShell desde la raíz del repositorio, seleccionando un perfil por vez:

    $k6 = (Resolve-Path 'trabajo/practica9_verificacion/tools/k6/k6-v2.3.0-windows-amd64/k6.exe').Path
    $env:PERFIL = 'load'  # también admite stress o spike
    & $k6 run 'qa/practica9/rendimiento/perfiles_load_stress_spike_k6.js'
    Remove-Item Env:PERFIL
    node qa/practica9/rendimiento/analizar_perfiles_20261106.mjs

**Pendientes para validar el sistema completo:** ejecutar mediciones de YOLO con muestras y usuarios autorizados en staging, medir CPU y RAM y cola Celery/Redis, ampliar pruebas React, revisar autenticación horizontal, cerrar hallazgos de seguridad y repetir ZAP; documentar aceptación con usuario real.
