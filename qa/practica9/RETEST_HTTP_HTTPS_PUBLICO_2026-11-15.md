# Práctica 9 — retest HTTP→HTTPS después del cambio de Dokploy

**Corte observado:** 15/11/2026 00:24:57 UTC (14/11/2026, Perú).

## Evidencia de infraestructura y seguridad (CP-24 y CP-26)

El commit de configuración previsto es `698c82f98afb2dd18ccc0538e031afd7b2368c4c`.
El control previo desde root (15/11 00:18:26 UTC) recibió `HTTP 404`
sin `Location`. En la verificación posterior desde Windows se ejecutó
`qa/practica9/verificar_redireccion_https.py`, que devolvió **RC=0**,
`CONFORME` para el alcance público sin autenticación:

| Prueba | Método | Resultado público |
|---|---|---|
| `http://microplasticos.duckdns.org/healthz/` | HEAD | **308**, Location al mismo path por HTTPS |
| `http://microplasticos.duckdns.org/healthz/` | GET | **301**, Location al mismo path por HTTPS (control adicional) |
| `https://microplasticos.duckdns.org/healthz/` | GET | **200**, Server: nginx/1.27.5 |
| `https://microplasticos.duckdns.org/media/analisis/originales/LL_C13.png` | HEAD | **403**, Server: nginx/1.27.5 |
| `https://microplasticos.duckdns.org/api/v1/private-media/analisis/999/original/` | HEAD anónimo | **401**, Server: nginx/1.27.5 |

Un segundo cliente `curl.exe` confirmó el **308** y el **403**. El
SSH restringido `pfcqa status` confirmó los cinco servicios Compose
activos, incluido Nginx recreado recientemente. Estos datos confirman la
redirección y el filtrado público, **no prueban por sí solos las dos
etiquetas activas de Traefik**: el administrador debe ejecutar el
verificador de routers con `docker inspect` después del despliegue.
Resultado esperado: exactamente dos routers sobre Nginx, uno
`microplasticos-http` (`web`, middleware redirect) y otro
`microplasticos-https` (`websecure`), y ninguno sobre backend.

## Evidencia local complementaria de permisos (CP-26)

Se ejecutó localmente:

```text
python manage.py test apps.api.test_private_media apps.api.test_legacy_media_block --settings=core.test_settings
Ran 17 tests in 0.654s
OK
```

Ambiente: Windows, `core.test_settings`, SQLite en memoria, checkout
`698c82f`. Son pruebas sintéticas de autorización JWT de
propietario, tercero y administrador, además de `X-Accel-Redirect` con
cabecera interna simulada. **No sustituyen** el ensayo E2E autenticado en
producción de propietario **200** y ajeno **404** a la misma imagen QA.

## Pendientes independientes

- Comprobación root de las etiquetas activas HTTP/HTTPS de Traefik.
- E2E autenticado con dos cuentas propias y recurso QA (sin enumerar IDs ajenos).
- CP-19 carga crítica 30 VU/600 s y CP-25 recuperación Redis/Celery/YOLO
  siguen sujetos a la autorización administrativa de scripts aislados.
- CP-18 evaluación científica y CP-21 acta de aceptación conservan
  sus limitaciones de evidencia original.

No interpretar esta ejecución como nuevo escaneo OWASP ZAP, prueba de carga
ni prueba de inferencia científica.
