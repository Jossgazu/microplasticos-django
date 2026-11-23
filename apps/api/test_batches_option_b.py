"""Plan B: DATASETM representa cada lote independiente de una MUESTRA."""

import tempfile
from datetime import date
from unittest.mock import patch
from uuid import uuid4

from django.test import override_settings
from rest_framework import status

from .models import Analisis, Dataset, Muestra, Particula, Usuario
from .tests import APIBaseTestCase, imagen_prueba


class LotesSeparadosTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=self.usuario)

    def crear_lote(self, *, muestra=None, clave=None):
        muestra = muestra or self.muestra
        return self.client.post(
            "/api/v1/datasets-analisis/",
            {"id_muestra": muestra.pk, "clave_lote": str(clave or uuid4())},
            format="json",
        )

    def crear_analisis(self, lote, *, estado="COMPLETADO"):
        return Analisis.objects.create(
            fk_muestra=self.muestra,
            fk_usuario=self.usuario,
            fk_dataset=lote,
            modelo_version="YOLO11-v1", canal_led="BLANCO", estado=estado,
            ruta_imagen_original=f"analisis/originales/lote-{lote.pk}.png",
        )

    def test_dos_lotes_una_muestra_no_mezclan_imagenes_ni_pdf(self):
        primera = self.crear_lote()
        segunda = self.crear_lote()
        self.assertEqual(primera.status_code, 201, primera.data)
        self.assertEqual(segunda.status_code, 201, segunda.data)
        id1 = primera.data["results"]["id_dataset"]
        id2 = segunda.data["results"]["id_dataset"]
        self.assertNotEqual(id1, id2)
        self.assertEqual(primera.data["results"]["id_muestra"], self.muestra.pk)
        a1 = self.crear_analisis(Dataset.objects.get(pk=id1))
        a2 = self.crear_analisis(Dataset.objects.get(pk=id2))

        listado = self.client.get("/api/v1/datasets-analisis/")
        self.assertEqual(listado.status_code, 200)
        self.assertEqual(listado.data["count"], 2)
        self.assertEqual({v["id_dataset"] for v in listado.data["results"]}, {id1, id2})
        self.assertEqual({v["id_muestra"] for v in listado.data["results"]}, {self.muestra.pk})

        detalles = [self.client.get(f"/api/v1/datasets-analisis/{id_lote}/")
                    for id_lote in (id1, id2)]
        self.assertEqual([v.status_code for v in detalles], [200, 200])
        self.assertEqual(
            [[v["id_analisis"] for v in response.data["results"]["analisis"]]
             for response in detalles], [[a1.pk], [a2.pk]],
        )

        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-option-b") as generar:
            pdf = self.client.get(
                f"/api/v1/datasets-analisis/{id1}/reporte/pdf/",
                HTTP_ACCEPT="application/pdf",
            )
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertEqual([a.pk for a in generar.call_args.args[0]], [a1.pk])
        self.assertIn(f"-dataset-{id1}.pdf", pdf["Content-Disposition"])

        # Una URL antigua por `analisis_ids` no puede mezclar ambos lotes.
        legado = self.client.get(
            "/api/v1/resultados/exportar/pdf/",
            {"analisis_ids": f"{a1.pk},{a2.pk}"},
            HTTP_ACCEPT="application/pdf",
        )
        self.assertEqual(legado.status_code, 400)

    def test_lote_idempotente_para_mismo_uuid_y_diferente_para_otro_uuid(self):
        clave = uuid4()
        primera = self.crear_lote(clave=clave)
        segunda = self.crear_lote(clave=clave)
        tercero = self.crear_lote()
        self.assertEqual(primera.status_code, 201)
        self.assertEqual(segunda.status_code, 200)
        self.assertEqual(tercero.status_code, 201)
        self.assertEqual(
            primera.data["results"]["id_dataset"], segunda.data["results"]["id_dataset"]
        )
        self.assertEqual(Dataset.objects.filter(fk_muestra=self.muestra).count(), 2)

    def test_no_se_puede_crear_lote_de_otra_muestra(self):
        otra = Usuario.objects.create_user(
            username="otro-plan-b", email="otro-plan-b@example.invalid",
            password="Segura12345!", nombres="Otro", apellidos="Usuario",
            fk_rol=self.rol,
        )
        ajena = Muestra.objects.create(
            fk_usuario=otra, codigo="AJENA-PLAN-B", punto_monitoreo="Arequipa",
            fecha_colecta=date(2026, 11, 1),
        )
        self.assertEqual(self.crear_lote(muestra=ajena).status_code, 404)
        for payload in ({"id_muestra": 0}, {"id_muestra": "1"},
                        {"id_muestra": self.muestra.pk, "fk_usuario": otra.pk},
                        {"id_muestra": self.muestra.pk, "clave_lote": "incorrecto"}):
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.client.post("/api/v1/datasets-analisis/", payload, format="json").status_code,
                    400,
                )

    def test_no_se_puede_asignar_imagen_de_una_muestra_a_dataset_ajeno(self):
        origen = self.crear_lote()
        id_dataset = origen.data["results"]["id_dataset"]
        segunda = Muestra.objects.create(
            fk_usuario=self.usuario, codigo="OTRA-MUESTRA-PLANB",
            punto_monitoreo="Moquegua", fecha_colecta=date(2026, 11, 1),
        )
        respuesta = self.client.post(
            "/api/v1/analisis/",
            {"muestra": segunda.pk, "dataset_id": id_dataset, "imagen": imagen_prueba()},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Analisis.objects.filter(fk_dataset_id=id_dataset).exists())

    def test_eliminar_un_lote_conserva_muestra_y_otro_lote(self):
        id1 = self.crear_lote().data["results"]["id_dataset"]
        id2 = self.crear_lote().data["results"]["id_dataset"]
        a1 = self.crear_analisis(Dataset.objects.get(pk=id1))
        a2 = self.crear_analisis(Dataset.objects.get(pk=id2))
        Particula.objects.create(
            fk_analisis=a1, area_um2=100, perimetro_um=40, circularidad=0.8,
            convexidad=1, clase_n1="PLASTICO", clase_n3="AZUL",
            clase_n4="FIBRA", confianza_n4=0.9,
        )
        admin = Usuario.objects.create_superuser(
            username="admin-plan-b", email="admin-plan-b@example.invalid",
            password="Segura12345!", nombres="Admin", apellidos="Reportes",
        )
        self.client.force_authenticate(user=admin)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.delete(f"/api/v1/admin/datasets-analisis/{id1}/")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK, respuesta.data)
        self.assertEqual(respuesta.data["results"]["id_dataset"], id1)
        self.assertEqual(respuesta.data["results"]["analisis_eliminados"], 1)
        self.assertTrue(Muestra.objects.filter(pk=self.muestra.pk).exists())
        self.assertFalse(Dataset.objects.filter(pk=id1).exists())
        self.assertTrue(Dataset.objects.filter(pk=id2).exists())
        self.assertTrue(Analisis.objects.filter(pk=a2.pk).exists())

    @override_settings(ANALISIS_ASINCRONO=True)
    @patch("apps.api.views.procesar_imagen.apply_async")
    def test_creacion_de_imagen_adjunta_dataset_id(self, publicar):
        lote = self.crear_lote().data["results"]["id_dataset"]
        respuesta = self.client.post(
            "/api/v1/analisis/",
            {"muestra": self.muestra.pk, "dataset_id": lote,
             "imagen": imagen_prueba(), "canal_led": "AZUL"},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, 202, respuesta.data)
        self.assertEqual(respuesta.data["results"]["id_dataset"], lote)
        self.assertEqual(Analisis.objects.get().fk_dataset_id, lote)
        self.assertEqual(Dataset.objects.get(pk=lote).total_imagenes, 1)
        publicar.assert_called_once()

    @override_settings(ANALISIS_ASINCRONO=True)
    @patch("apps.api.views.procesar_imagen.apply_async")
    def test_lote_acepta_imagen_100_y_rechaza_101_sin_almacenarla(self, publicar):
        lote_id = self.crear_lote().data["results"]["id_dataset"]
        lote = Dataset.objects.get(pk=lote_id)
        Analisis.objects.bulk_create([
            Analisis(
                fk_muestra=self.muestra, fk_usuario=self.usuario, fk_dataset=lote,
                modelo_version="v1", canal_led="BLANCO", estado="COMPLETADO",
                ruta_imagen_original=f"analisis/originales/previa-{i}.png",
            )
            for i in range(99)
        ])
        Dataset.objects.filter(pk=lote_id).update(total_imagenes=99)

        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            imagen_100 = self.client.post(
                "/api/v1/analisis/",
                {"muestra": self.muestra.pk, "dataset_id": lote_id,
                 "imagen": imagen_prueba("imagen-100.png")},
                format="multipart",
            )
            self.assertEqual(imagen_100.status_code, 202, imagen_100.data)
            self.assertEqual(Analisis.objects.filter(fk_dataset_id=lote_id).count(), 100)
            self.assertEqual(Dataset.objects.get(pk=lote_id).total_imagenes, 100)

            imagen_101 = self.client.post(
                "/api/v1/analisis/",
                {"muestra": self.muestra.pk, "dataset_id": lote_id,
                 "imagen": imagen_prueba("imagen-101.png")},
                format="multipart",
            )
            self.assertEqual(imagen_101.status_code, 400, imagen_101.data)
            self.assertIn("100 imágenes", str(imagen_101.data))
            self.assertEqual(Analisis.objects.filter(fk_dataset_id=lote_id).count(), 100)
            self.assertEqual(Dataset.objects.get(pk=lote_id).total_imagenes, 100)
            publicar.assert_called_once()

            # El límite pertenece al lote, no a la muestra ni al usuario.
            segundo_id = self.crear_lote().data["results"]["id_dataset"]
            nuevo = self.client.post(
                "/api/v1/analisis/",
                {"muestra": self.muestra.pk, "dataset_id": segundo_id,
                 "imagen": imagen_prueba("nuevo-lote.png")},
                format="multipart",
            )
            self.assertEqual(nuevo.status_code, 202, nuevo.data)
            self.assertEqual(Dataset.objects.get(pk=segundo_id).total_imagenes, 1)
