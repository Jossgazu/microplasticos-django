"""Pruebas sin Redis externo: despacho, estado, idempotencia e historial."""

import tempfile
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status

from .models import Analisis, Particula
from .tasks import procesar_imagen
from .tests import APIBaseTestCase, imagen_prueba


@override_settings(ANALISIS_ASINCRONO=True)
class ColaAnalisisTests(APIBaseTestCase):
    @patch("apps.api.views.procesar_imagen.apply_async")
    def test_post_devuelve_202_y_crea_trabajo_persistente(self, publicar):
        self.autenticar()
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            respuesta = self.client.post(
                "/api/v1/analisis/",
                {"muestra_id": self.muestra.pk, "canal_led": "BLANCO", "imagen": imagen_prueba("LC C4.png")},
                format="multipart",
            )
            self.assertEqual(respuesta.status_code, status.HTTP_202_ACCEPTED)
            registro = Analisis.objects.get(pk=respuesta.data["results"]["id_analisis"])
            self.assertEqual(registro.estado, "EN_COLA")
            self.assertEqual(registro.nombre_archivo_original, "LC C4.png")
            self.assertNotIn("LC C4", registro.ruta_imagen_original.name)
            self.assertIsNotNone(registro.id_tarea)
            self.assertTrue(registro.ruta_imagen_original.storage.exists(registro.ruta_imagen_original.name))
            self.assertEqual(registro.particulas.count(), 0)
            publicar.assert_called_once_with(
                args=[registro.pk], task_id=registro.id_tarea, queue="analisis"
            )
            detalle = self.client.get(f"/api/v1/analisis/{registro.pk}/")
            self.assertEqual(detalle.status_code, status.HTTP_200_OK)
            self.assertEqual(detalle.data["results"]["estado"], "EN_COLA")
            self.assertEqual(detalle.data["results"]["nombre_archivo_original"], "LC C4.png")
            listado = self.client.get("/api/v1/analisis/?estado=EN_COLA")
            self.assertEqual(listado.status_code, status.HTTP_200_OK)
            self.assertEqual(listado.data["count"], 1)

    @patch("apps.api.views.procesar_imagen.apply_async")
    def test_tres_imagenes_aceptadas_sin_inferencia_en_la_peticion(self, publicar):
        self.autenticar()
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            for i in range(3):
                respuesta = self.client.post(
                    "/api/v1/analisis/",
                    {"muestra_id": self.muestra.pk, "imagen": imagen_prueba(f"imagen_{i}.png")},
                    format="multipart",
                )
                self.assertEqual(respuesta.status_code, status.HTTP_202_ACCEPTED)
            self.assertEqual(Analisis.objects.filter(estado="EN_COLA").count(), 3)
            self.assertEqual(publicar.call_count, 3)
            self.assertEqual(Particula.objects.count(), 0)
            tareas = list(Analisis.objects.values_list("id_tarea", flat=True))
            self.assertEqual(len(set(tareas)), 3)

    @patch("apps.api.views.procesar_imagen.apply_async", side_effect=ConnectionError("Redis caído"))
    def test_falla_del_broker_no_deja_trabajo_falsamente_en_colado(self, publicar):
        self.autenticar()
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            respuesta = self.client.post(
                "/api/v1/analisis/",
                {"muestra_id": self.muestra.pk, "imagen": imagen_prueba()},
                format="multipart",
            )
            self.assertEqual(respuesta.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
            analisis = Analisis.objects.get()
            self.assertEqual(analisis.estado, "ERROR")
            self.assertIn("cola", analisis.error_procesamiento)

    @patch("apps.api.views.procesar_imagen.apply_async")
    @patch("apps.api.services.analisis.servicio_yolo.analizar")
    def test_worker_procesa_una_sola_vez_y_reintento_es_idempotente(self, analizar, publicar):
        analizar.return_value = {
            "detecciones": [{
                "area_um2": 120.5, "perimetro_um": 44.2, "circularidad": 0.75,
                "convexidad": 1.0, "confianza": 0.91,
                "color": "AZUL", "clase": "fibra", "bbox_xyxy": [1, 2, 20, 22],
            }],
            "imagen_anotada": imagen_prueba().read(),
            "modelo_version": "yolo11m-test",
        }
        self.autenticar()
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            respuesta = self.client.post(
                "/api/v1/analisis/",
                {"muestra_id": self.muestra.pk, "imagen": imagen_prueba()},
                format="multipart",
            )
            pk = respuesta.data["results"]["id_analisis"]
            primera = procesar_imagen.apply(args=[pk]).get()
            segunda = procesar_imagen.apply(args=[pk]).get()
            self.assertEqual(primera["estado"], "COMPLETADO")
            self.assertEqual(segunda["estado"], "COMPLETADO")
            analisis = Analisis.objects.get(pk=pk)
            self.assertEqual(analisis.estado, "COMPLETADO")
            self.assertIsNotNone(analisis.fecha_inicio_procesamiento)
            self.assertIsNotNone(analisis.fecha_fin_procesamiento)
            self.assertEqual(analisis.particulas.count(), 1)
            analizar.assert_called_once()
