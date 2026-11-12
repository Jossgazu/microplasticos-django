"""Edición y eliminación segura de lotes de análisis desde administración."""

import tempfile
from datetime import date
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import IntegrityError
from django.test import override_settings
from rest_framework import status

from .models import Analisis, Dataset, Muestra, Particula, Usuario
from .tests import APIBaseTestCase


@override_settings(
    DATASETS_ANALISIS_CACHE_SEGUNDOS=30,
    HISTORIAL_CACHE_SEGUNDOS=30,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class AdminDatasetsMutacionesTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.carpeta_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.carpeta_media.cleanup)
        entorno = override_settings(MEDIA_ROOT=self.carpeta_media.name)
        entorno.enable()
        self.addCleanup(entorno.disable)

        self.otra = Usuario.objects.create_user(
            username="otra-datasets", email="otra-datasets@example.com",
            password="Clave2026!", nombres="Otra", apellidos="Investigadora", fk_rol=self.rol,
        )
        self.ajena = Muestra.objects.create(
            fk_usuario=self.otra, codigo="AJENA-001", punto_monitoreo="Laguna",
            fecha_colecta=date(2026, 11, 1),
        )
        self.dataset = self.crear_lote(self.muestra)
        self.dataset_ajeno = self.crear_lote(self.ajena)
        self.admin = Usuario.objects.create_superuser(
            username="admin-mutaciones", email="admin-mutaciones@example.com",
            password="Clave2026!", nombres="Administrador", apellidos="Global",
        )
        self.url = f"/api/v1/admin/datasets-analisis/{self.dataset_ajeno.pk}/"
        self.client.force_authenticate(user=self.admin)

    def crear_lote(self, muestra, nombre=None):
        return Dataset.objects.create(
            fk_usuario=muestra.fk_usuario,
            fk_muestra=muestra,
            nombre=nombre or f"Lote {muestra.codigo}",
            version=f"lote-{Dataset.objects.count() + 1}",
        )

    def archivo(self, nombre, contenido=b"datos de imagen"):
        almacenamiento = Analisis._meta.get_field("ruta_imagen_original").storage
        return almacenamiento.save(nombre, ContentFile(contenido))

    def analisis(self, muestra=None, estado="COMPLETADO", original=None, anotada=None, dataset=None):
        muestra = muestra or self.ajena
        if dataset is None:
            dataset = self.dataset_ajeno if muestra.pk == self.ajena.pk else self.dataset
        return Analisis.objects.create(
            fk_muestra=muestra,
            fk_dataset=dataset,
            fk_usuario=muestra.fk_usuario,
            modelo_version="v1",
            canal_led="BLANCO",
            estado=estado,
            ruta_imagen_original=original or f"analisis/originales/{muestra.pk}-test.png",
            ruta_imagen_segmentada=anotada,
        )

    def particula(self, analisis):
        return Particula.objects.create(
            fk_analisis=analisis, area_um2=100, perimetro_um=40, circularidad=0.8,
            convexidad=1, clase_n1="PLASTICO", clase_n3="AZUL",
            clase_n4="FIBRA", confianza_n4=0.9,
        )

    def test_admin_lista_todos_y_patch_de_otro_usuario_conserva_propietario(self):
        fila = self.analisis()
        self.particula(fila)
        listado = self.client.get("/api/v1/admin/datasets-analisis/")
        self.assertEqual(listado.status_code, 200)
        self.assertEqual(listado.data["count"], 2)

        self.client.force_authenticate(user=self.otra)
        previo = self.client.get("/api/v1/datasets-analisis/")
        self.assertEqual(previo.data["results"][0]["codigo"], "AJENA-001")
        self.client.force_authenticate(user=self.admin)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            respuesta = self.client.patch(self.url, {
                "codigo": "AJENA-EDITADA",
                "punto_monitoreo": "Río", "fecha_colecta": "2026-11-05",
                "latitud": "-16.402000", "longitud": "-71.530000",
                "observaciones": "Datos revisados por administración",
            }, format="json")
            self.assertEqual(respuesta.status_code, 200, respuesta.data)
            registro = respuesta.data["results"]
            self.assertEqual(registro["codigo"], "AJENA-EDITADA")
            self.assertEqual(registro["id_dataset"], self.dataset_ajeno.pk)
            self.assertEqual(registro["usuario"]["id_usuario"], self.otra.pk)
            self.assertEqual(registro["total_imagenes"], 1)
            self.assertEqual(len(registro["analisis"]), 1)
            self.assertEqual(registro["analisis"][0]["id_analisis"], fila.pk)
        self.assertEqual(len(callbacks), 1)

        self.ajena.refresh_from_db()
        self.assertEqual(self.ajena.codigo, "AJENA-EDITADA")
        self.assertEqual(self.ajena.fk_usuario, self.otra)
        self.assertEqual(Analisis.objects.get(pk=fila.pk).fk_muestra_id, self.ajena.pk)
        self.assertEqual(Analisis.objects.get(pk=fila.pk).fk_dataset_id, self.dataset_ajeno.pk)

        self.client.force_authenticate(user=self.otra)
        actualizado = self.client.get("/api/v1/datasets-analisis/")
        self.assertEqual(actualizado.data["results"][0]["codigo"], "AJENA-EDITADA")
        self.client.force_authenticate(user=self.admin)
        actualizado_admin = self.client.get("/api/v1/admin/datasets-analisis/")
        self.assertIn("AJENA-EDITADA", [item["codigo"] for item in actualizado_admin.data["results"]])

    def test_patch_valida_campos_y_rechaza_cambiar_propietario_o_ids(self):
        datos_invalidos = [
            {"fk_usuario": self.admin.pk},
            {"usuario": self.admin.pk},
            {"id_muestra": self.muestra.pk},
            {"latitud": "-95.0"},
            {"longitud": "-200.0"},
            {"fecha_colecta": "fecha-no-valida"},
            {"codigo": self.muestra.codigo},
            {"codigo": "x" * 21},
            {},
        ]
        for cuerpo in datos_invalidos:
            with self.subTest(cuerpo=cuerpo):
                response = self.client.patch(self.url, cuerpo, format="json")
                self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Muestra.objects.get(pk=self.ajena.pk).codigo, "AJENA-001")
        self.assertEqual(Muestra.objects.get(pk=self.ajena.pk).fk_usuario, self.otra)

    def test_admin_elimina_dataset_imagenes_particulas_y_archivos_tras_commit(self):
        original = self.archivo("analisis/originales/unico.jpg")
        anotada = self.archivo("analisis/segmentadas/unico.jpg")
        imagen1 = self.analisis(original=original, anotada=anotada)
        imagen2 = self.analisis(estado="ERROR", original=original, anotada=None)
        self.particula(imagen1)
        self.particula(imagen1)
        self.particula(imagen2)
        almacenamiento = imagen1.ruta_imagen_original.storage
        self.assertTrue(almacenamiento.exists(original))
        self.assertTrue(almacenamiento.exists(anotada))

        self.client.force_authenticate(user=self.otra)
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/").data["count"], 1)
        self.assertEqual(self.client.get("/api/v1/analisis/").data["count"], 2)
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(self.client.get("/api/v1/admin/datasets-analisis/").data["count"], 2)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            respuesta = self.client.delete(self.url)
            self.assertEqual(respuesta.status_code, 200, respuesta.data)
            self.assertEqual(respuesta.data["results"], {
                "id_dataset": self.dataset_ajeno.pk,
                "id_muestra": self.ajena.pk,
                "eliminado": True,
                "analisis_eliminados": 2,
                "particulas_eliminadas": 3,
                "archivos_programados": 2,
            })
            self.assertFalse(Dataset.objects.filter(pk=self.dataset_ajeno.pk).exists())
            self.assertTrue(Muestra.objects.filter(pk=self.ajena.pk).exists())
            self.assertFalse(Analisis.objects.filter(pk__in=[imagen1.pk, imagen2.pk]).exists())
            self.assertFalse(Particula.objects.filter(fk_analisis_id__in=[imagen1.pk, imagen2.pk]).exists())
            # Nunca borra archivos antes de confirmar la transacción.
            self.assertTrue(almacenamiento.exists(original))
            self.assertTrue(almacenamiento.exists(anotada))
        self.assertEqual(len(callbacks), 1)
        self.assertFalse(almacenamiento.exists(original))
        self.assertFalse(almacenamiento.exists(anotada))
        self.assertTrue(Muestra.objects.filter(pk=self.muestra.pk).exists())
        self.assertTrue(Dataset.objects.filter(pk=self.dataset.pk).exists())

        self.client.force_authenticate(user=self.otra)
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/").data["count"], 0)
        self.assertEqual(self.client.get("/api/v1/analisis/").data["count"], 0)
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(self.client.get("/api/v1/admin/datasets-analisis/").data["count"], 1)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.delete(self.url).status_code, 404)

    def test_archivo_compartido_con_otra_muestra_se_conserva(self):
        compartido = self.archivo("analisis/originales/compartido.png")
        self.analisis(original=compartido)
        self.analisis(self.muestra, original=compartido)
        almacenamiento = Analisis._meta.get_field("ruta_imagen_original").storage

        with self.captureOnCommitCallbacks(execute=True):
            eliminado = self.client.delete(self.url)
        self.assertEqual(eliminado.status_code, 200)
        self.assertTrue(almacenamiento.exists(compartido))
        self.assertEqual(Analisis.objects.filter(fk_muestra=self.muestra).count(), 1)

        with self.captureOnCommitCallbacks(execute=True):
            otro = self.client.delete(f"/api/v1/admin/datasets-analisis/{self.dataset.pk}/")
        self.assertEqual(otro.status_code, 200)
        self.assertFalse(almacenamiento.exists(compartido))
        self.assertEqual(Muestra.objects.filter(pk__in=[self.muestra.pk, self.ajena.pk]).count(), 2)

    def test_no_elimina_archivos_de_datasets_zip_de_entrenamiento(self):
        compartido = self.archivo("analisis/originales/dataset-zip.zip")
        self.analisis(original=compartido)
        dataset_zip = Dataset.objects.create(
            fk_usuario=self.otra, nombre="ZIP protegido", version="v1", archivo=compartido
        )
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.delete(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(Dataset.objects.filter(pk=dataset_zip.pk).exists())
        self.assertTrue(Analisis._meta.get_field("ruta_imagen_original").storage.exists(compartido))

    def test_no_borra_si_hay_imagenes_encoladas_o_en_proceso(self):
        terminada = self.analisis(estado="COMPLETADO")
        particula = self.particula(terminada)
        en_cola = self.analisis(estado="EN_COLA")
        respuesta = self.client.delete(self.url)
        self.assertEqual(respuesta.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(Muestra.objects.filter(pk=self.ajena.pk).exists())
        self.assertTrue(Particula.objects.filter(pk=particula.pk).exists())

        en_cola.estado = "EN_PROCESO"
        en_cola.save(update_fields=["estado"])
        respuesta = self.client.delete(self.url)
        self.assertEqual(respuesta.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Analisis.objects.filter(fk_muestra=self.ajena).count(), 2)

    def test_lote_vacio_puede_eliminarse_sin_archivos(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"]["analisis_eliminados"], 0)
        self.assertEqual(response.data["results"]["archivos_programados"], 0)
        self.assertTrue(Muestra.objects.filter(pk=self.ajena.pk).exists())
        self.assertFalse(Dataset.objects.filter(pk=self.dataset_ajeno.pk).exists())

    def test_usuario_normal_no_puede_editar_ni_borrar_ni_ver_admin(self):
        for usuario in (self.usuario, self.otra):
            self.client.force_authenticate(user=usuario)
            self.assertEqual(self.client.get("/api/v1/admin/datasets-analisis/").status_code, 403)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.client.patch(self.url, {"codigo": "ILEGAL"}, format="json").status_code, 403)
            self.assertEqual(self.client.delete(self.url).status_code, 403)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.patch(self.url, {"codigo": "ILEGAL"}, format="json").status_code, 401)
        self.assertEqual(self.client.delete(self.url).status_code, 401)
        self.assertEqual(Muestra.objects.get(pk=self.ajena.pk).codigo, "AJENA-001")

    def test_falla_storage_posterior_al_commit_no_resucita_filas(self):
        original = self.archivo("analisis/originales/limpieza-falla.png")
        self.analisis(original=original)
        almacenamiento = Analisis._meta.get_field("ruta_imagen_original").storage
        with patch.object(almacenamiento, "delete", side_effect=OSError("No se puede borrar")):
            with self.assertLogs("apps.api.services.datasets_analisis", level="ERROR"):
                with self.captureOnCommitCallbacks(execute=True):
                    respuesta = self.client.delete(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(Muestra.objects.filter(pk=self.ajena.pk).exists())
        self.assertFalse(Dataset.objects.filter(pk=self.dataset_ajeno.pk).exists())
        self.assertTrue(almacenamiento.exists(original))

    def test_rollback_no_borra_filas_ni_archivos_ante_error_db(self):
        original = self.archivo("analisis/originales/rollback.png")
        fila = self.analisis(original=original)
        particula = self.particula(fila)
        with patch.object(Dataset, "delete", side_effect=IntegrityError("fallo de BD")):
            respuesta = self.client.delete(self.url)
        self.assertEqual(respuesta.status_code, 409)
        self.assertTrue(Muestra.objects.filter(pk=self.ajena.pk).exists())
        self.assertTrue(Dataset.objects.filter(pk=self.dataset_ajeno.pk).exists())
        self.assertTrue(Analisis.objects.filter(pk=fila.pk).exists())
        self.assertTrue(Particula.objects.filter(pk=particula.pk).exists())
        self.assertTrue(fila.ruta_imagen_original.storage.exists(original))

    def test_eliminar_un_lote_no_elimina_otro_de_la_misma_muestra(self):
        restante = self.crear_lote(self.ajena, nombre="Segundo lote de la misma muestra")
        eliminado = self.analisis(original=self.archivo("analisis/originales/primero.jpg"))
        conservado = self.analisis(
            dataset=restante, original=self.archivo("analisis/originales/segundo.jpg")
        )
        self.particula(conservado)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.delete(self.url)
        self.assertEqual(respuesta.status_code, 200, respuesta.data)
        self.assertEqual(respuesta.data["results"]["id_dataset"], self.dataset_ajeno.pk)
        self.assertFalse(Analisis.objects.filter(pk=eliminado.pk).exists())
        self.assertTrue(Analisis.objects.filter(pk=conservado.pk, fk_dataset=restante).exists())
        self.assertTrue(Muestra.objects.filter(pk=self.ajena.pk).exists())
        self.assertTrue(Dataset.objects.filter(pk=restante.pk).exists())
        detalle = self.client.get(f"/api/v1/admin/datasets-analisis/{restante.pk}/")
        self.assertEqual(detalle.status_code, 200)
        self.assertEqual(
            [item["id_analisis"] for item in detalle.data["results"]["analisis"]],
            [conservado.pk],
        )

    def test_schema_contiene_patch_y_delete(self):
        esquema = self.client.get("/api/schema/", HTTP_ACCEPT="application/json").json()
        operaciones = esquema["paths"]["/api/v1/admin/datasets-analisis/{id}/"]
        self.assertIn("patch", operaciones)
        self.assertIn("delete", operaciones)
