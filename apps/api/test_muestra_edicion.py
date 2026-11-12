"""Edición de muestras propias desde Volver a datos, sin re-crear el lote."""

from datetime import date

from django.core.cache import cache
from django.test import override_settings
from rest_framework import status

from .models import Analisis, Dataset, Muestra, Usuario
from .tests import APIBaseTestCase


@override_settings(
    DATASETS_ANALISIS_CACHE_SEGUNDOS=30,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class MuestraPropiaEdicionTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.client.force_authenticate(user=self.usuario)
        self.url = f"/api/v1/muestras/{self.muestra.pk}/"
        self.dataset = Dataset.objects.create(
            fk_muestra=self.muestra, fk_usuario=self.usuario,
            nombre="Lote principal MOQ-2026-001", version="lote-edicion-1",
        )

    def test_get_y_patch_actualizan_misma_muestra_y_conservan_analisis(self):
        analisis = Analisis.objects.create(
            fk_usuario=self.usuario, fk_muestra=self.muestra, fk_dataset=self.dataset,
            canal_led="BLANCO",
            modelo_version="yolo-v1", ruta_imagen_original="analisis/originales/muestra.png",
            estado="COMPLETADO",
        )
        original = self.client.get(self.url)
        self.assertEqual(original.status_code, 200)
        self.assertEqual(original.data["results"]["codigo"], "MOQ-2026-001")

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            editada = self.client.patch(self.url, {
                "codigo": "MOQ-2026-019", "fecha_colecta": "2026-11-06",
                "punto_monitoreo": "Calacoa", "latitud": "-16.400000",
                "longitud": "-71.550000", "observaciones": "Microplásticos",
            }, format="json")
        self.assertEqual(editada.status_code, 200, editada.data)
        self.assertEqual(editada.data["results"]["id_muestra"], self.muestra.pk)
        self.assertEqual(editada.data["results"]["fecha_colecta"], "2026-11-06")
        self.assertEqual(editada.data["results"]["codigo"], "MOQ-2026-019")
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(Muestra.objects.count(), 1)
        self.assertEqual(Analisis.objects.get(pk=analisis.pk).fk_muestra_id, self.muestra.pk)
        self.assertEqual(Analisis.objects.get(pk=analisis.pk).fk_dataset_id, self.dataset.pk)
        self.assertEqual(Analisis.objects.get(pk=analisis.pk).ruta_imagen_original.name, "analisis/originales/muestra.png")
        self.assertEqual(self.client.get(self.url).data["results"]["punto_monitoreo"], "Calacoa")

    def test_no_autorizado_ni_ajeno_pueden_editar_o_consultar_muestra(self):
        otro = Usuario.objects.create_user(
            username="otro-edicion", email="otro-edicion@example.com",
            password="Clave2026!", nombres="Otra", apellidos="Persona", fk_rol=self.rol,
        )
        self.client.force_authenticate(user=otro)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.patch(self.url, {"codigo": "AJENO"}, format="json").status_code, 404)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.patch(self.url, {"codigo": "AJENO"}, format="json").status_code, 401)
        self.assertEqual(Muestra.objects.get(pk=self.muestra.pk).codigo, "MOQ-2026-001")

    def test_errores_de_validacion_no_cambian_muestra_ni_crean_otra(self):
        for payload in (
            {"codigo": ""}, {"codigo": "X" * 21},
            {"codigo": "MOQ-2026-003", "latitud": -99},
            {"latitud": "n/a"}, {"longitud": 190},
            {"fecha_colecta": "no-es-fecha"},
            {"fk_usuario": 999}, {"id_muestra": 999}, {},
        ):
            with self.subTest(payload=payload):
                r = self.client.patch(self.url, payload, format="json")
                self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)
        self.assertEqual(Muestra.objects.count(), 1)
        self.assertEqual(Muestra.objects.get(pk=self.muestra.pk).codigo, "MOQ-2026-001")

    def test_codigo_duplicado_400_sin_archivos_ni_cambio_de_propietario(self):
        otro = Muestra.objects.create(
            codigo="CODIGO-OCUPADO", fk_usuario=self.usuario,
            punto_monitoreo="Otro", fecha_colecta=date(2026, 11, 5),
        )
        r = self.client.patch(self.url, {"codigo": otro.codigo}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Muestra.objects.count(), 2)
        self.assertEqual(self.muestra.fk_usuario, self.usuario)

    def test_cache_listas_y_detalle_invalidado_al_confirmar_edicion(self):
        primero = self.client.get("/api/v1/datasets-analisis/")
        detalle = self.client.get(f"/api/v1/datasets-analisis/{self.dataset.pk}/")
        self.assertEqual(primero.data["results"][0]["id_dataset"], self.dataset.pk)
        self.assertEqual(primero.data["results"][0]["codigo"], "MOQ-2026-001")
        self.assertEqual(detalle.data["results"]["punto_monitoreo"], "Carumas")
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.patch(self.url, {"punto_monitoreo": "Nuevo sitio"}, format="json")
        self.assertEqual(respuesta.status_code, 200)
        nuevo = self.client.get("/api/v1/datasets-analisis/")
        nuevo_detalle = self.client.get(f"/api/v1/datasets-analisis/{self.dataset.pk}/")
        self.assertEqual(nuevo.data["results"][0]["punto_monitoreo"], "Nuevo sitio")
        self.assertEqual(nuevo_detalle.data["results"]["punto_monitoreo"], "Nuevo sitio")
        self.assertEqual(nuevo_detalle.data["results"]["id_dataset"], self.dataset.pk)

    def test_sin_cambios_de_esquema_swagger_incluye_metodos(self):
        esquema = self.client.get("/api/schema/", HTTP_ACCEPT="application/json").json()
        self.assertIn("get", esquema["paths"]["/api/v1/muestras/{id}/"])
        self.assertIn("patch", esquema["paths"]["/api/v1/muestras/{id}/"])
