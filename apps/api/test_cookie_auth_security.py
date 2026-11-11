"""Regresión de seguridad para sesiones JWT con refresh HttpOnly.

Ejecutar con:
    python manage.py test apps.api.test_cookie_auth_security --settings=core.test_settings

Los tests utilizan verificación real de CSRF, a diferencia de APIClient por defecto.
"""

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken, UntypedToken

from .models import Rol, Usuario


FRONTEND = "https://microplasticosvee.netlify.app"
API = "/api/v1/auth/"
CLAVE = "ClaveSegura2026!"


@override_settings(
    DEBUG=False,
    CSRF_COOKIE_SECURE=True,
    CSRF_COOKIE_HTTPONLY=True,
    CSRF_COOKIE_SAMESITE="None",
    SESSION_COOKIE_SECURE=True,
    AUTH_REFRESH_COOKIE_SECURE=True,
    AUTH_REFRESH_COOKIE_SAMESITE="None",
    SECURE_HSTS_SECONDS=31536000,
)
class CookieAuthSecurityTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient(enforce_csrf_checks=True)
        rol = Rol.objects.create(nombre="INVESTIGADOR")
        self.usuario = Usuario.objects.create_user(
            username="usuario-seguro",
            email="seguro@example.test",
            password=CLAVE,
            nombres="Usuario",
            apellidos="Seguro",
            fk_rol=rol,
        )

    def csrf(self, cliente=None):
        cliente = cliente or self.client
        respuesta = cliente.get(f"{API}csrf/", secure=True, HTTP_ORIGIN=FRONTEND)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn("csrftoken", respuesta.cookies)
        return respuesta.data["results"]["csrfToken"]

    def post_seguro(self, path, data=None, *, csrf=None, cliente=None, origin=FRONTEND):
        cliente = cliente or self.client
        cabeceras = {"HTTP_ORIGIN": origin}
        if csrf is not None:
            cabeceras["HTTP_X_CSRFTOKEN"] = csrf
        return cliente.post(f"{API}{path}", data or {}, format="json", secure=True, **cabeceras)

    def login(self, *, cliente=None, csrf=None):
        cliente = cliente or self.client
        if csrf is None:
            csrf = self.csrf(cliente)
        respuesta = self.post_seguro(
            "token/", {"email": self.usuario.email, "password": CLAVE},
            cliente=cliente, csrf=csrf,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return respuesta, csrf

    def test_csrf_bootstrap_anonimo_crea_cookie_compatible_con_netlify(self):
        respuesta = self.client.get(f"{API}csrf/", secure=True, HTTP_ORIGIN=FRONTEND)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.data["results"]["csrfToken"])
        self.assertEqual(respuesta.cookies["csrftoken"]["samesite"], "None")
        self.assertTrue(respuesta.cookies["csrftoken"]["secure"])
        self.assertTrue(respuesta.cookies["csrftoken"]["httponly"])
        self.assertEqual(respuesta["Access-Control-Allow-Origin"], FRONTEND)
        self.assertEqual(respuesta["Access-Control-Allow-Credentials"], "true")
        self.assertIn("Content-Security-Policy-Report-Only", respuesta)
        self.assertEqual(respuesta["Strict-Transport-Security"], "max-age=31536000")
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")

    def test_registro_requiere_csrf_y_devuelve_refresh_solo_en_cookie(self):
        payload = {
            "nombre_completo": "Ana Velasco",
            "email": "ana@example.test",
            "password": CLAVE,
        }
        self.assertEqual(self.post_seguro("registro/", payload).status_code, 403)
        token = self.csrf()
        respuesta = self.post_seguro("registro/", payload, csrf=token)
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        datos = respuesta.data["results"]
        self.assertIn("access", datos)
        self.assertIn("user", datos)
        self.assertNotIn("refresh", datos)
        self.assertEqual(datos["user"]["email"], payload["email"])
        self.assertTrue(Usuario.objects.filter(email=payload["email"]).exists())
        cookie = respuesta.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
        self.assertEqual(cookie["path"], "/api/v1/auth/")
        self.assertEqual(cookie["samesite"], "None")
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(int(cookie["max-age"]), 7 * 24 * 3600)

    def test_login_rechaza_csrf_faltante_y_origen_desconocido(self):
        payload = {"email": self.usuario.email, "password": CLAVE}
        self.assertEqual(self.post_seguro("token/", payload).status_code, 403)
        csrf = self.csrf()
        self.assertEqual(self.post_seguro("token/", payload, csrf="invalido").status_code, 403)
        self.assertEqual(
            self.post_seguro("token/", payload, csrf=csrf, origin="https://evil.example").status_code,
            403,
        )
        respuesta = self.post_seguro("token/", payload, csrf=csrf)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertNotIn("refresh", respuesta.data["results"])
        self.assertIn(settings.AUTH_REFRESH_COOKIE_NAME, respuesta.cookies)

    def test_login_con_correo_no_registrado_no_produce_error_500(self):
        csrf = self.csrf()
        respuesta = self.post_seguro(
            "token/",
            {"email": "desconocido@example.invalid", "password": CLAVE},
            csrf=csrf,
        )
        self.assertEqual(respuesta.status_code, 401, respuesta.content)

    def test_login_contrasena_incorrecta_responde_401(self):
        csrf = self.csrf()
        respuesta = self.post_seguro(
            "token/",
            {"email": self.usuario.email, "password": "ClaveEquivocada2026!"},
            csrf=csrf,
        )
        self.assertEqual(respuesta.status_code, 401, respuesta.content)

    def test_login_desde_dominio_personalizado_con_cookie_csrf(self):
        origen = "https://microplastscan.online"
        respuesta_csrf = self.client.get(f"{API}csrf/", secure=True, HTTP_ORIGIN=origen)
        self.assertEqual(respuesta_csrf.status_code, 200)
        self.assertIn("csrftoken", respuesta_csrf.cookies)
        respuesta = self.post_seguro(
            "token/",
            {"email": self.usuario.email, "password": CLAVE},
            csrf=respuesta_csrf.data["results"]["csrfToken"],
            origin=origen,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn(settings.AUTH_REFRESH_COOKIE_NAME, respuesta.cookies)

    def test_login_access_sigue_autorizando_perfil_sin_session_server(self):
        respuesta, _ = self.login()
        token = respuesta.data["results"]["access"]
        perfil = self.client.get(
            f"{API}perfil/", secure=True, HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        self.assertEqual(perfil.status_code, 200)
        self.assertEqual(perfil.data["results"]["email"], self.usuario.email)
        self.assertEqual(APIClient().get(f"{API}perfil/").status_code, 401)

    def test_refresh_cookie_exige_csrf_y_rota_revocando_anterior(self):
        _, csrf = self.login()
        nombre = settings.AUTH_REFRESH_COOKIE_NAME
        original = self.client.cookies[nombre].value
        self.assertEqual(self.post_seguro("token/refresh/").status_code, 403)
        self.assertEqual(self.post_seguro("token/refresh/", csrf="invalido").status_code, 403)
        self.assertEqual(
            self.post_seguro("token/refresh/", csrf=csrf, origin="https://evil.example").status_code,
            403,
        )
        respuesta = self.post_seguro("token/refresh/", csrf=csrf)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn("access", respuesta.data["results"])
        self.assertNotIn("refresh", respuesta.data["results"])
        nuevo = respuesta.cookies[nombre].value
        self.assertNotEqual(original, nuevo)
        self.assertTrue(respuesta.cookies[nombre]["secure"])
        self.assertTrue(respuesta.cookies[nombre]["httponly"])
        jti_original = UntypedToken(original).get("jti")
        self.assertTrue(BlacklistedToken.objects.filter(token__jti=jti_original).exists())

        # Reponer manualmente una cookie antigua NO debe recuperar la sesión.
        self.client.cookies[nombre] = original
        anterior = self.post_seguro("token/refresh/", csrf=csrf)
        self.assertEqual(anterior.status_code, 401)
        self.assertIn(nombre, anterior.cookies)
        self.assertEqual(anterior.cookies[nombre]["max-age"], 0)

    def test_logout_invalida_refresh_sin_exigir_access_no_expirado(self):
        _, csrf = self.login()
        respuesta_refresh = self.post_seguro("token/refresh/", csrf=csrf)
        self.assertEqual(respuesta_refresh.status_code, 200)
        nuevo = self.client.cookies[settings.AUTH_REFRESH_COOKIE_NAME].value
        self.assertEqual(self.post_seguro("cerrar-sesion/").status_code, 403)
        self.assertEqual(
            self.post_seguro("cerrar-sesion/", csrf=csrf, origin="https://evil.example").status_code,
            403,
        )
        logout = self.post_seguro("cerrar-sesion/", csrf=csrf)
        self.assertEqual(logout.status_code, 200, logout.content)
        self.assertEqual(logout.cookies[settings.AUTH_REFRESH_COOKIE_NAME]["max-age"], 0)
        self.assertTrue(BlacklistedToken.objects.filter(token__jti=UntypedToken(nuevo)["jti"]).exists())

        # El browser ya no puede renovar la sesión una vez borrada la cookie.
        self.assertEqual(self.post_seguro("token/refresh/", csrf=csrf).status_code, 401)

    def test_refresh_sin_cookie_no_acepta_refresh_en_json_legacy(self):
        csrf = self.csrf()
        token = str(RefreshToken.for_user(self.usuario))
        respuesta = self.post_seguro("token/refresh/", {"refresh": token}, csrf=csrf)
        self.assertEqual(respuesta.status_code, 401)

    def test_logout_sin_cookie_es_idempotente_pero_csrf_obligatorio(self):
        token = self.csrf()
        self.assertEqual(self.post_seguro("cerrar-sesion/").status_code, 403)
        self.assertEqual(self.post_seguro("cerrar-sesion/", csrf=token).status_code, 200)
        self.assertEqual(self.post_seguro("cerrar-sesion/", csrf=token).status_code, 200)


    # La cuota se sustituye para verificar el bloqueo, sin intentar fuerza bruta.
    @override_settings(
        REST_FRAMEWORK={
            **settings.REST_FRAMEWORK,
            "DEFAULT_THROTTLE_RATES": {
                **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
                "auth_login": "2/min",
            },
        }
    )
    def test_login_limitado_por_ip_anonima(self):
        token = self.csrf()
        payload = {"email": self.usuario.email, "password": "incorrecta"}
        respuestas = [self.post_seguro("token/", payload, csrf=token) for _ in range(3)]
        self.assertEqual(
            [respuesta.status_code for respuesta in respuestas], [401, 401, 429],
            [respuesta.content[:260] for respuesta in respuestas],
        )
