"""Pruebas de CORS y de disponibilidad usadas por Netlify y Docker."""

from django.test import TestCase

ORIGEN_NETLIFY = "https://microplasticosvee.netlify.app"
ORIGEN_PRODUCCION = "https://microplastscan.online"


class CORSYSaludTests(TestCase):
    def test_dominio_personalizado_aceptado_por_cors_y_csrf(self):
        from django.conf import settings

        self.assertIn(ORIGEN_PRODUCCION, settings.CSRF_TRUSTED_ORIGINS)
        respuesta = self.client.options(
            "/api/v1/auth/token/",
            HTTP_ORIGIN=ORIGEN_PRODUCCION,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type, x-csrftoken",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Access-Control-Allow-Origin"], ORIGEN_PRODUCCION)

    def test_preflight_de_login_acepta_netlify(self):
        respuesta = self.client.options(
            "/api/v1/auth/token/",
            HTTP_ORIGIN=ORIGEN_NETLIFY,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type, authorization",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Access-Control-Allow-Origin"], ORIGEN_NETLIFY)
        self.assertIn("POST", respuesta["Access-Control-Allow-Methods"])

    def test_perfil_sin_token_conserva_cors_en_respuesta_401(self):
        respuesta = self.client.get(
            "/api/v1/auth/perfil/", HTTP_ORIGIN=ORIGEN_NETLIFY
        )
        self.assertEqual(respuesta.status_code, 401)
        self.assertEqual(respuesta["Access-Control-Allow-Origin"], ORIGEN_NETLIFY)

    def test_no_permite_origen_arbitrario(self):
        respuesta = self.client.options(
            "/api/v1/auth/token/",
            HTTP_ORIGIN="https://dominio-no-autorizado.example",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        )
        self.assertNotIn("Access-Control-Allow-Origin", respuesta)

    def test_healthz_comprueba_disponibilidad_de_aplicacion_y_bd(self):
        respuesta = self.client.get("/healthz/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json(), {"status": "ok"})
