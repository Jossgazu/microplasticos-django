"""Regresión: la versión importada debe caber en los análisis persistidos."""

import tempfile
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status

from .models import Analisis, Entrenamiento
from .tests import APIBaseTestCase, imagen_prueba


class VersionModeloPersistenteTests(APIBaseTestCase):
    def test_longitud_de_version_de_analisis_igual_a_version_importada(self):
        self.assertGreaterEqual(
            Analisis._meta.get_field("modelo_version").max_length,
            Entrenamiento._meta.get_field("version").max_length,
        )

    @override_settings(ANALISIS_ASINCRONO=False)
    @patch("apps.api.services.analisis.servicio_yolo.analizar")
    def test_analisis_sincrono_almacena_version_de_30_caracteres(self, analizar):
        version = "v" * 30
        analizar.return_value = {
            "detecciones": [{
                "area_um2": 120.5,
                "perimetro_um": 44.2,
                "circularidad": 0.75,
                "convexidad": 1.0,
                "confianza": 0.91,
                "color": "AZUL",
                "clase": "fibra",
                "bbox_xyxy": [1, 2, 20, 22],
            }],
            "imagen_anotada": imagen_prueba().read(),
            "modelo_version": version,
        }
        self.autenticar()
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            respuesta = self.client.post(
                "/api/v1/analisis/",
                {"muestra_id": self.muestra.pk, "imagen": imagen_prueba()},
                format="multipart",
            )
            self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED)
            analisis = Analisis.objects.get(pk=respuesta.data["results"]["id_analisis"])
            self.assertEqual(analisis.modelo_version, version)
            # SQLite no verifica varchar(n), por eso también comprobamos la
            # definición del campo y su validación Django.
            analisis.full_clean()

    @override_settings(ANALISIS_ASINCRONO=False)
    @patch("apps.api.services.analisis.servicio_yolo.analizar", side_effect=OSError("Lectura fallida"))
    def test_error_de_inferencia_deja_registro_en_error_y_responde_503(self, analizar):
        self.autenticar()
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            respuesta = self.client.post(
                "/api/v1/analisis/",
                {"muestra_id": self.muestra.pk, "imagen": imagen_prueba()},
                format="multipart",
            )
            self.assertEqual(respuesta.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
            registro = Analisis.objects.get()
            self.assertEqual(registro.estado, "ERROR")
            self.assertTrue(registro.error_procesamiento)

    @override_settings(ANALISIS_ASINCRONO=True)
    @patch("apps.api.views.AnalisisCreateSerializer.save", side_effect=PermissionError("Acceso denegado"))
    def test_error_de_permisos_en_media_es_explicito_y_no_http_500(self, guardar):
        self.autenticar()
        respuesta = self.client.post(
            "/api/v1/analisis/",
            {"muestra_id": self.muestra.pk, "imagen": imagen_prueba()},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertIn("almacenamiento", str(respuesta.data))
