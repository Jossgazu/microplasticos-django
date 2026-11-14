"""Pruebas inocuas de entradas hostiles: SQLi, XSS e IDOR.

Estas pruebas verifican el comportamiento de rutas específicas en una BD
SQLite temporal. No son un pentest ni demuestran ausencia universal de XSS/SQLi.
"""

from datetime import date
from html import escape
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from rest_framework import serializers
from rest_framework.test import APITestCase

from .models import Muestra, Rol, Usuario
from .serializers import AnalisisCreateSerializer


class ImagenInvalidaSinHeifTests(SimpleTestCase):
    def test_archivo_invalido_con_plugin_heif_ausente_devuelve_error_validacion(self):
        imagen = SimpleUploadedFile("falsa.png", b"esto no es un PNG", content_type="image/png")
        error = ModuleNotFoundError("No module named 'pi_heif'", name="pi_heif")
        with patch("apps.api.serializers.Image.open", side_effect=error):
            with self.assertRaises(serializers.ValidationError) as context:
                AnalisisCreateSerializer().validate_imagen(imagen)
        self.assertIn("El archivo no contiene una imagen válida", str(context.exception))

    def test_error_de_dependencia_no_relacionada_no_se_oculta(self):
        imagen = SimpleUploadedFile("falsa.png", b"esto no es un PNG", content_type="image/png")
        error = ModuleNotFoundError("No module named 'otro_modulo'", name="otro_modulo")
        with patch("apps.api.serializers.Image.open", side_effect=error):
            with self.assertRaises(ModuleNotFoundError):
                AnalisisCreateSerializer().validate_imagen(imagen)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class EntradasHostilesAisladasTests(APITestCase):
    def setUp(self):
        rol, _ = Rol.objects.get_or_create(nombre="INVESTIGADOR")
        self.alice = Usuario.objects.create_user(
            username="alice-security",
            email="alice-security@example.com",
            password="ClaveSegura2026!",
            nombres="Alice",
            apellidos="Prueba",
            fk_rol=rol,
        )
        self.bob = Usuario.objects.create_user(
            username="bob-security",
            email="bob-security@example.com",
            password="ClaveSegura2026!",
            nombres="Bob",
            apellidos="Prueba",
            fk_rol=rol,
        )
        self.alice_muestra = Muestra.objects.create(
            fk_usuario=self.alice,
            codigo="ALICE-01",
            punto_monitoreo="Laboratorio propio",
            fecha_colecta=date(2026, 11, 1),
        )
        self.bob_muestra = Muestra.objects.create(
            fk_usuario=self.bob,
            codigo="BOB-01",
            punto_monitoreo="Laboratorio privado",
            fecha_colecta=date(2026, 11, 1),
        )
        self.client.force_authenticate(user=self.alice)

    def test_sql_injection_en_filtro_no_modifica_query_ni_exfiltra_otros_usuarios(self):
        """Las expresiones SQL se tratan como cadenas, no como consulta ejecutable."""
        for payload in ("' OR 1=1 --", "' UNION SELECT password FROM USUARIO --", "'; DROP TABLE USUARIO; --"):
            with self.subTest(payload=payload):
                respuesta = self.client.get("/api/v1/muestras/", {"codigo": payload})
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta.data["count"], 0)
        self.assertEqual(Usuario.objects.count(), 2, "La tabla de usuarios no debe alterarse")
        despues = self.client.get("/api/v1/muestras/")
        self.assertEqual(despues.status_code, 200)
        self.assertEqual(despues.data["count"], 1)
        self.assertEqual(despues.data["results"][0]["codigo"], "ALICE-01")

    def test_xss_en_metadatos_se_entrega_como_texto_json_no_como_html_ejecutable(self):
        """La API no inserta un script en una respuesta HTML; React debe escapar texto."""
        payload = '<img src=x onerror=alert("xss")>'
        respuesta = self.client.post(
            "/api/v1/muestras/",
            {
                "codigo": "XSS-01",
                "punto_monitoreo": payload,
                "fecha_colecta": "2026-11-02",
                "observaciones": "<script>alert(1)</script>",
            },
            format="json",
        )
        self.assertEqual(respuesta.status_code, 201)
        self.assertTrue(respuesta["Content-Type"].startswith("application/json"))
        self.assertEqual(respuesta.data["results"]["punto_monitoreo"], payload)
        self.assertEqual(
            respuesta.data["results"]["observaciones"], "<script>alert(1)</script>"
        )
        # Validar representación codificable como texto HTML, no ejecución
        # (el escape lo hace React en los componentes textuales).
        self.assertIn("&lt;img", escape(payload))
        self.assertIn("&lt;script", escape("<script>alert(1)</script>"))

    def test_idor_muestra_ajena_devuelve_404_y_no_expone_datos(self):
        respuesta = self.client.get(f"/api/v1/muestras/{self.bob_muestra.pk}/")
        self.assertEqual(respuesta.status_code, 404)
        propia = self.client.get(f"/api/v1/muestras/{self.alice_muestra.pk}/")
        self.assertEqual(propia.status_code, 200)

    def test_entrada_sql_como_path_no_altera_acceso(self):
        respuesta = self.client.get(f"/api/v1/muestras/{self.bob_muestra.pk}%20OR%201=1/")
        self.assertEqual(respuesta.status_code, 404)
