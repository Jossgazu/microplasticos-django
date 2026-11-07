# Verificación · Prefijo API duplicado y protección contra elevación de privilegios

**Fecha:** 6 de noviembre de 2026 (America/Lima).  
**Alcance:** repositorios locales `/django-microplasticos` y `/django-microplasticos/frontend`; comprobación pública anónima de rutas.  
**Estado:** código corregido y probado localmente. **No se efectuó despliegue a Netlify ni Dokploy en esta sesión.**

## 1. Defecto reproducido: `/api/v1/api/v1`

Antes, `frontend/src/lib/api.ts` definía `API_URL=/api/v1` en Netlify, y `buildUrl(path)` concatenaba el prefijo a **cualquier** ruta relativa. Sin embargo, `AnalisisSerializer` ya devuelve URLs como:

```text
https://microplasticos.duckdns.org/api/v1/private-media/analisis/68/anotada/
```

El visor de imágenes extraía `/api/v1/private-media/analisis/68/anotada/` y `fetchApi` la concatenaba otra vez:

```text
ANTES: https://microplasticosveee.netlify.app/api/v1/api/v1/private-media/analisis/68/anotada/
AHORA: https://microplasticosveee.netlify.app/api/v1/private-media/analisis/68/anotada/
```

El login no tenía el problema porque la solicitud usa `/auth/token/`, es decir, no incluye el prefijo completo.

### Corrección

- **Nueva función centralizada** `frontend/src/lib/apiUrl.ts` con `normalizarBaseApi` y `construirUrlApi`. Recibe rutas de recurso como `/auth/token/`, rutas ya prefijadas como `/api/v1/private-media/...`, o URLs absolutas generadas por Django y siempre construye una única ruta final. Si se introduce deliberadamente `/api/v1/api/v1`, se rechaza en lugar de emitir una URL inválida.
- `frontend/src/lib/api.ts`: todos los requests, incluido refresh, login, paginación, descarga de originales/anotadas y ZIP/modelos, pasan por el mismo constructor. Al descargar archivos protegidos se conserva la validación de la URL recibida, se extrae solo la ruta y se añade el JWT a **la URL del origen configurado**; no se envían credenciales al host de un enlace arbitrario.
- **`frontend/.env` y `.env.example`** actualizados a `VITE_API_URL=/api/v1`. Se eliminó el dominio `sslip.io` obsoleto del archivo local.
- `frontend/vite.config.ts`: proxy local de `/api` a `http://127.0.0.1:8000`; Netlify ya usa `frontend/public/_redirects` para enviar `/api/*` a DuckDNS. No es necesario definir URL absoluta de DuckDNS en `VITE_API_URL` si se usa este proxy.

### Configurar Netlify para el despliegue

1. En la configuración del sitio de Netlify, comprobar la variable de compilación `VITE_API_URL`. Establecer exactamente **`/api/v1`** para la rama/entorno de producción, sin barra final ni `https://`.
2. Volver a compilar/publicar el frontend. Cambiar `frontend/.env` local **no altera automáticamente** una variable ya configurada en Netlify ni actualiza la versión publicada.
3. Revisar que `dist/_redirects` contenga `/api/* https://microplasticos.duckdns.org/api/:splat 200`.
4. En Network del navegador comprobar una llamada a `/api/v1/private-media/analisis/<id>/anotada/` (una única versión) y `Authorization: Bearer ...` en el request, **sin copiar ni publicar el token**. El servidor debe devolver 200 solo si el usuario es propietario/admin; 401 sin JWT y 404 si el recurso es ajeno o inexistente.
5. Después del despliegue, validar login/CSRF, refresco por cookie HttpOnly, panel, reporte e imágenes de distintos usuarios; probar también en ventana privada. El frontend antiguo seguirá enviando la URL duplicada hasta publicar un nuevo build.

### Evidencia pública anónima, sin descargar imágenes privadas

El 6 de noviembre de 2026 se consultaron rutas de forma anónima:

| Solicitud GET | Resultado real |
|---|---:|
| `https://microplasticosveee.netlify.app/api/v1/private-media/analisis/68/anotada/` | **401** |
| `https://microplasticos.duckdns.org/api/v1/private-media/analisis/68/anotada/` | **401** |
| `https://microplasticosveee.netlify.app/api/v1/auth/csrf/` | **200** |

Esto verifica que la ruta correcta **sí se enruta a la API**, y que los archivos exigen autenticación. La captura proporcionada con `/api/v1/api/v1/...` era un 404 de Netlify y no demostraba que faltase el archivo. **No se comprobó con la cuenta de producción del usuario**, ni se descargó ninguna micrografía.

## 2. Seguridad de creación de usuarios y de roles

### Contrato público

`POST /api/v1/auth/registro/` solo permite:

```json
{
  "nombre_completo": "Persona de Prueba",
  "email": "ejemplo@example.test",
  "password": "[contraseña elegida por el usuario]"
}
```

El servidor asigna `fk_rol=INVESTIGADOR`; `is_staff=False` e `is_superuser=False`. El cliente no decide el rol en este endpoint. Se fortaleció `RegistroSerializer.validate` para rechazar campos inesperados con HTTP 400, incluidos `rol`, `fk_rol`, `fk_rol_id`, `is_staff`, `is_superuser`, `activo`, `id_usuario`, `user_permissions` y un objeto `user` que intente asignar roles.

`/api/v1/admin/usuarios/` y `/api/v1/admin/usuarios/<id>/` exigen `EsAdministrador`: la comprobación utiliza `request.user.fk_rol.nombre` cargado de la **base de datos**, no un estado editable del frontend ni la claim `rol` del JWT. También se hizo estricta la lista de campos que pueden enviar los serializadores de administración. Un administrador autorizado puede crear un usuario con rol `ADMINISTRADOR`, pero esto por sí solo no asigna `is_superuser=True` de Django.

### Pruebas realizadas

Archivo nuevo `apps/api/test_privilege_escalation.py`, usando APIClient real con comprobación de CSRF y usuarios ficticios aislados (**8/8 pruebas específicas correctas**):

| Escenario | HTTP / verificación esperada | Resultado local |
|---|---|---|
| Registro público normal | 201; `INVESTIGADOR`, no staff ni superuser | PASA |
| Registro con campos `rol=ADMINISTRADOR` / flags / fk_rol / id_usuario | 400; no se crea usuario | PASA |
| Login con `rol=ADMINISTRADOR` / `is_superuser=True` adicionales | 401; rol de la cuenta sigue `INVESTIGADOR` | PASA |
| Investigador intenta crear admin en endpoint administrativo | 403; no se crea usuario | PASA |
| Investigador intenta elevar su propio rol o modificar al admin | 403; no cambia la base de datos | PASA |
| JWT de pruebas con claim `rol=ADMINISTRADOR` y permisos falsos pero usuario investigador en BD | 403 en endpoints admin; perfil continúa `INVESTIGADOR` | PASA |
| Administrador autorizado crea otro administrador | 201 con rol negocio; Django staff/superuser falsos | PASA |
| Incluso un administrador introduce `is_superuser` extra en alta/edición | 400; no se persisten los flags | PASA |

**Estos tests usan cuentas creadas en la BD SQLite de prueba**, no los usuarios reales con ID 1 y 5 proporcionados en la conversación. El hecho de modificar con DevTools el rol mostrado en React no concede permisos en Django. El control de acceso depende de autenticación JWT válida y del rol actual de la cuenta almacenado por el backend.

## 3. Verificaciones completas

| Herramienta | Resultado |
|---|---|
| Django `manage.py test apps.api --settings=core.test_settings` | **147/147 OK, 0 errores, 0 fallos** (11,131 s, ejecución final) |
| Django `manage.py check --settings=core.test_settings` | **0 errores** |
| Django `makemigrations --check --dry-run` | **No changes detected** |
| React/Vite `npm run test` | **25/25 Vitest OK**, 7 archivos |
| `npm run lint` | **OK** |
| `npm run build` | **OK** |
| `git diff --check` en raíz y frontend | **OK** |

Evidencias de ejecución:

- `qa/practica9/seguridad/regresion_privilegios_20261106.log` (suite completa Django).
- `qa/practica9/funcional/frontend_url_tests_20261106.log`.
- `qa/practica9/funcional/frontend_url_lint_20261106.log`.
- `qa/practica9/funcional/frontend_url_build_20261106.log`.
- `frontend/src/lib/apiUrl.test.ts` y `frontend/src/lib/api.test.ts`, que comprueban las rutas que fallaban en las muestras 68 y 74, paginación y destino seguro del JWT.

## 4. Riesgos y límites

- Las pruebas locales verifican **estas** rutas y casos de manipulación, no la imposibilidad de todos los ataques. No se ejecutó fuzzing ni ZAP activo contra producción.
- La compilación nueva **aún debe publicarse** en Netlify. Hasta ese momento seguirá existiendo el problema del URL duplicado en el frontend publicado.
- `VITE_API_URL` es una variable de **compilación** de Vite. Si el dashboard de Netlify define otro valor, ese valor puede prevalecer sobre el archivo local. Por eso hay que verificar la configuración de despliegue.
- El usuario compartió un JWT de acceso completo al presentar la evidencia. Tratarlo como secreto expuesto: no volver a compartir tokens en capturas/logs; cerrar sesión y volver a iniciar sesión si sigue activo. El cierre del refresh no revoca necesariamente un access ya emitido: este seguirá siendo utilizable hasta expirar, salvo revocación adicional en el backend.
