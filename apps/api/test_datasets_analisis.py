"""Contratos, aislamiento, paginación y caché de DATASETM por lote."""

import tempfile
from datetime import date
from unittest.mock import patch

from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from .models import Analisis, Casilla, Dataset, MediaImagen, Muestra, Particula, Rol, Usuario
from .services.datasets_analisis import invalidar_datasets_analisis
from .tasks import procesar_imagen
from .tests import APIBaseTestCase, imagen_prueba


class DatasetsAnalisisTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=self.usuario)
        self.dataset = self.crear_lote(self.muestra)

    def crear_lote(self, muestra, *, nombre=None):
        return Dataset.objects.create(
            fk_muestra=muestra,
            fk_usuario=muestra.fk_usuario,
            nombre=nombre or f"Lote {muestra.codigo}",
            version=f"lote-{Dataset.objects.count() + 1}",
        )

    def crear_imagen(self, muestra=None, *, dataset=None, estado="COMPLETADO", indice=1, segmentada=True):
        muestra = muestra or self.muestra
        if dataset is None:
            dataset = self.dataset if muestra.pk == self.muestra.pk else self.crear_lote(muestra)
        return Analisis.objects.create(
            fk_usuario=muestra.fk_usuario,
            fk_muestra=muestra,
            fk_dataset=dataset,
            modelo_version="v1",
            canal_led="BLANCO",
            ruta_imagen_original=f"analisis/originales/{muestra.pk}-{indice}.png",
            ruta_imagen_segmentada=(
                f"analisis/segmentadas/{muestra.pk}-{indice}.png" if segmentada else None
            ),
            estado=estado,
        )

    def crear_particula(self, analisis):
        return Particula.objects.create(
            fk_analisis=analisis,
            area_um2=100,
            perimetro_um=40,
            circularidad=0.8,
            convexidad=1,
            clase_n1="PLASTICO",
            clase_n3="AZUL",
            clase_n4="FIBRA",
            confianza_n4=0.9,
        )

    def test_listado_y_detalle_representan_lote_con_dos_imagenes(self):
        primera = self.crear_imagen(indice=1)
        self.crear_particula(primera)
        self.crear_particula(primera)
        segunda = self.crear_imagen(estado="ERROR", indice=2, segmentada=False)

        respuesta = self.client.get("/api/v1/datasets-analisis/")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(respuesta.data["count"], 1)
        lote = respuesta.data["results"][0]
        self.assertEqual(lote["id_dataset"], self.dataset.pk)
        self.assertEqual(lote["id_muestra"], self.muestra.pk)
        self.assertEqual(lote["total_imagenes"], 2)
        self.assertEqual(lote["total_analisis"], 2)
        self.assertEqual(lote["total_particulas"], 2)
        self.assertEqual(
            lote["estados"],
            {"EN_COLA": 0, "EN_PROCESO": 0, "COMPLETADO": 1, "ERROR": 1},
        )
        self.assertEqual(lote["estado"], "PARCIAL")
        self.assertEqual(lote["imagen_reciente"]["id_analisis"], segunda.pk)
        self.assertEqual(
            lote["preview_url"],
            f"http://testserver/api/v1/private-media/analisis/{segunda.pk}/original/",
        )

        detalle = self.client.get(f"/api/v1/datasets-analisis/{self.dataset.pk}/")
        self.assertEqual(detalle.status_code, status.HTTP_200_OK)
        imagenes = detalle.data["results"]["analisis"]
        self.assertEqual(len(imagenes), 2)
        self.assertEqual(imagenes[0]["id_analisis"], segunda.pk)
        self.assertEqual(imagenes[1]["total_particulas"], 2)
        self.assertEqual(
            imagenes[1]["ruta_imagen_segmentada"],
            f"http://testserver/api/v1/private-media/analisis/{primera.pk}/anotada/",
        )

    def test_usuario_no_puede_ver_lotes_de_otros_y_admin_ve_todos(self):
        otro = Usuario.objects.create_user(
            username="otro-datasets",
            email="otro-datasets@example.com",
            password="ClaveSegura2026!",
            nombres="Ana",
            apellidos="López",
            fk_rol=self.rol,
        )
        ajena = Muestra.objects.create(
            fk_usuario=otro,
            codigo="PRIVADA-DATASET",
            punto_monitoreo="Otro laboratorio",
            fecha_colecta=date(2026, 11, 1),
        )
        imagen_ajena = self.crear_imagen(ajena)
        lote_ajeno = imagen_ajena.fk_dataset
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/").data["count"], 1)
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/", {"buscar": "PRIVADA-DATASET"}).data["count"], 0)
        self.assertEqual(
            self.client.get(f"/api/v1/datasets-analisis/{lote_ajeno.pk}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get("/api/v1/admin/datasets-analisis/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        admin = Usuario.objects.create_superuser(
            username="admin-datasets",
            email="admin-datasets@example.com",
            password="ClaveSegura2026!",
            nombres="Administrador",
            apellidos="Pruebas",
        )
        self.client.force_authenticate(user=admin)
        globales = self.client.get("/api/v1/admin/datasets-analisis/")
        self.assertEqual(globales.status_code, status.HTTP_200_OK)
        self.assertEqual(globales.data["count"], 2)
        self.assertEqual(
            {row["usuario"]["id_usuario"] for row in globales.data["results"]},
            {otro.pk, self.usuario.pk},
        )
        filtradas = self.client.get(f"/api/v1/admin/datasets-analisis/?usuario={otro.pk}")
        self.assertEqual(filtradas.data["count"], 1)
        self.assertEqual(filtradas.data["results"][0]["id_muestra"], ajena.pk)
        self.assertEqual(filtradas.data["results"][0]["id_dataset"], lote_ajeno.pk)
        detalle = self.client.get(f"/api/v1/admin/datasets-analisis/{lote_ajeno.pk}/")
        self.assertEqual(detalle.status_code, status.HTTP_200_OK)
        self.assertEqual(len(detalle.data["results"]["analisis"]), 1)

    def test_busqueda_general_por_nombre_codigo_lugar_id_y_filtros(self):
        self.dataset.nombre = "Campaña ambiental noviembre"
        self.dataset.save(update_fields=["nombre"])
        self.muestra.punto_monitoreo = "Cayma, Arequipa"
        self.muestra.save(update_fields=["punto_monitoreo"])
        self.crear_imagen()
        otro = self.crear_lote(self.muestra, nombre="Campaña diciembre")
        for buscar, esperados in [
            ("ambiental", {self.dataset.pk}),
            ("cayma", {self.dataset.pk, otro.pk}),
            (self.muestra.codigo, {self.dataset.pk, otro.pk}),
            (f"#{otro.pk}", {otro.pk}),
            ("no existe", set()),
        ]:
            with self.subTest(buscar=buscar):
                respuesta = self.client.get("/api/v1/datasets-analisis/", {"buscar": buscar})
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual({r["id_dataset"] for r in respuesta.data["results"]}, esperados)
        respuesta = self.client.get("/api/v1/datasets-analisis/", {
            "buscar": "campaña", "estado": "COMPLETADO", "punto_monitoreo": "Arequipa",
        })
        self.assertEqual([r["id_dataset"] for r in respuesta.data["results"]], [self.dataset.pk])
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/", {"buscar": "x" * 201}).status_code, 400)

    def test_paginacion_y_filtros_sin_serializar_historial_completo(self):
        for indice in range(1, 101):
            muestra = Muestra.objects.create(
                fk_usuario=self.usuario,
                codigo=f"LOTE-{indice:03}",
                punto_monitoreo="Arequipa",
                fecha_colecta=date(2026, 11, 1),
            )
            analisis = self.crear_imagen(muestra, indice=indice)
            self.crear_particula(analisis)

        with CaptureQueriesContext(connection) as consultas:
            respuesta = self.client.get("/api/v1/datasets-analisis/?page=1&page_size=100")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(respuesta.data["count"], 101)
        self.assertEqual(len(respuesta.data["results"]), 100)
        self.assertIn("page=2", respuesta.data["next"])
        self.assertLessEqual(len(consultas), 6, "El listado no debe provocar consultas N+1")

        alias = self.client.get("/api/v1/datasets-analisis/?p=1&page_size=100")
        self.assertEqual(alias.data["results"], respuesta.data["results"])
        filtrada = self.client.get("/api/v1/datasets-analisis/?estado=SIN_IMAGENES")
        self.assertEqual(filtrada.data["count"], 1)
        invalido = self.client.get("/api/v1/datasets-analisis/?estado=NO_EXISTE")
        self.assertEqual(invalido.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(
        DATASETS_ANALISIS_CACHE_SEGUNDOS=30,
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    )
    def test_cache_invalida_lote_nuevo_para_usuario_y_admin(self):
        cache.clear()
        admin = Usuario.objects.create_superuser(
            username="admin-cache",
            email="admin-cache@example.com",
            password="ClaveSegura2026!",
            nombres="Admin",
            apellidos="Cache",
        )
        self.client.force_authenticate(user=admin)
        self.assertEqual(self.client.get("/api/v1/admin/datasets-analisis/").data["count"], 1)

        self.client.force_authenticate(user=self.usuario)
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/").data["count"], 1)
        creada = self.client.post(
            "/api/v1/muestras/",
            {"codigo": "CACHE-001", "punto_monitoreo": "Arequipa", "fecha_colecta": "2026-11-01"},
            format="json",
        )
        self.assertEqual(creada.status_code, status.HTTP_201_CREATED)
        # Crear una MUESTRA sin un DATASETM no registra aún un lote.
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/").data["count"], 1)
        lote = self.client.post(
            "/api/v1/datasets-analisis/",
            {"id_muestra": creada.data["results"]["id_muestra"]},
            format="json",
        )
        self.assertEqual(lote.status_code, status.HTTP_201_CREATED, lote.data)
        self.assertIn("id_dataset", lote.data["results"])
        self.assertEqual(self.client.get("/api/v1/datasets-analisis/").data["count"], 2)

        self.client.force_authenticate(user=admin)
        self.assertEqual(self.client.get("/api/v1/admin/datasets-analisis/").data["count"], 2)
        invalidar_datasets_analisis(self.usuario.pk)

    @override_settings(
        DATASETS_ANALISIS_CACHE_SEGUNDOS=30,
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    )
    @patch("apps.api.services.analisis.servicio_yolo.analizar")
    def test_celery_actualiza_cache_del_dueno_y_admin(self, analizar):
        cache.clear()
        analizar.return_value = {
            "detecciones": [
                {
                    "area_um2": 100, "perimetro_um": 40, "circularidad": 0.8,
                    "convexidad": 1, "confianza": 0.9, "color": "AZUL",
                    "clase": "fibra", "bbox_xyxy": [1, 2, 10, 20],
                }
            ],
            "imagen_anotada": imagen_prueba().read(),
            "modelo_version": "v1",
        }
        admin = Usuario.objects.create_superuser(
            username="admin-worker",
            email="admin-worker@example.com",
            password="ClaveSegura2026!",
            nombres="Admin",
            apellidos="Worker",
        )
        self.client.force_authenticate(user=admin)
        self.assertEqual(
            self.client.get("/api/v1/admin/datasets-analisis/").data["results"][0]["estado"],
            "SIN_IMAGENES",
        )

        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            analisis = self.crear_imagen(estado="EN_COLA", segmentada=False)
            invalidar_datasets_analisis(self.usuario.pk)
            self.client.force_authenticate(user=self.usuario)
            antes = self.client.get("/api/v1/datasets-analisis/").data["results"][0]
            self.assertEqual(antes["estado"], "EN_COLA")

            self.client.force_authenticate(user=admin)
            antes_admin = self.client.get("/api/v1/admin/datasets-analisis/").data["results"][0]
            self.assertEqual(antes_admin["estado"], "EN_COLA")

            self.assertEqual(procesar_imagen.apply(args=[analisis.pk]).get()["estado"], "COMPLETADO")

            self.client.force_authenticate(user=self.usuario)
            despues = self.client.get("/api/v1/datasets-analisis/").data["results"][0]
            self.assertEqual(despues["estado"], "COMPLETADO")
            self.assertEqual(despues["total_particulas"], 1)
            self.assertEqual(
                despues["preview_url"],
                f"http://testserver/api/v1/private-media/analisis/{analisis.pk}/anotada/",
            )

            self.client.force_authenticate(user=admin)
            despues_admin = self.client.get("/api/v1/admin/datasets-analisis/").data["results"][0]
            self.assertEqual(despues_admin["estado"], "COMPLETADO")

    @override_settings(
        DATASETS_ANALISIS_CACHE_SEGUNDOS=30,
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    )
    @patch("apps.api.services.analisis.servicio_yolo.analizar", side_effect=OSError("Falla YOLO"))
    def test_celery_error_final_invalida_estado_en_cache(self, _analizar):
        cache.clear()
        analisis = self.crear_imagen(estado="EN_COLA", segmentada=False)
        antes = self.client.get("/api/v1/datasets-analisis/").data["results"][0]
        self.assertEqual(antes["estado"], "EN_COLA")
        # En este intento Celery ya agotó los dos reintentos permitidos.
        self.assertEqual(
            procesar_imagen.apply(args=[analisis.pk], retries=2).get()["estado"],
            "ERROR",
        )
        despues = self.client.get("/api/v1/datasets-analisis/").data["results"][0]
        self.assertEqual(despues["estado"], "ERROR")
        self.assertEqual(despues["estados"]["ERROR"], 1)

    @override_settings(
        DATASETS_ANALISIS_CACHE_SEGUNDOS=30,
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
        ALLOWED_HOSTS=["testserver", "a.example", "b.example"],
    )
    def test_cache_separa_host_para_urls_absolutas_de_imagenes(self):
        cache.clear()
        self.crear_imagen()
        con_host_a = self.client.get(
            "/api/v1/datasets-analisis/", HTTP_HOST="a.example"
        ).data["results"][0]
        con_host_b = self.client.get(
            "/api/v1/datasets-analisis/", HTTP_HOST="b.example"
        ).data["results"][0]
        self.assertTrue(con_host_a["preview_url"].startswith("http://a.example/api/v1/private-media/"))
        self.assertTrue(con_host_b["preview_url"].startswith("http://b.example/api/v1/private-media/"))

    @override_settings(DATASETS_ANALISIS_CACHE_SEGUNDOS=30)
    def test_si_redis_falla_la_consulta_continua(self):
        with patch(
            "apps.api.services.datasets_analisis.cache.get",
            side_effect=ConnectionError("Redis desconectado"),
        ):
            respuesta = self.client.get("/api/v1/datasets-analisis/")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(respuesta.data["count"], 1)

    def test_dos_lotes_en_misma_muestra_se_listan_y_aislan_por_id_dataset(self):
        primero = self.crear_imagen(indice=1)
        otro_lote = self.crear_lote(self.muestra, nombre="Segundo lote de la muestra")
        segundo = self.crear_imagen(dataset=otro_lote, indice=2, estado="ERROR")
        self.crear_particula(primero)

        listado = self.client.get("/api/v1/datasets-analisis/")
        self.assertEqual(listado.status_code, 200)
        self.assertEqual(listado.data["count"], 2)
        self.assertEqual(
            {item["id_dataset"] for item in listado.data["results"]},
            {self.dataset.pk, otro_lote.pk},
        )
        self.assertEqual(
            {item["id_muestra"] for item in listado.data["results"]},
            {self.muestra.pk},
        )
        primero_detalle = self.client.get(f"/api/v1/datasets-analisis/{self.dataset.pk}/")
        segundo_detalle = self.client.get(f"/api/v1/datasets-analisis/{otro_lote.pk}/")
        self.assertEqual(
            [item["id_analisis"] for item in primero_detalle.data["results"]["analisis"]],
            [primero.pk],
        )
        self.assertEqual(
            [item["id_analisis"] for item in segundo_detalle.data["results"]["analisis"]],
            [segundo.pk],
        )
        self.assertEqual(primero_detalle.data["results"]["total_particulas"], 1)
        self.assertEqual(segundo_detalle.data["results"]["total_particulas"], 0)

    def test_sin_jwt_retorna_401(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self.client.get("/api/v1/datasets-analisis/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_reporte_agrupado_conserva_contratos_y_aisla_lotes(self):
        primera = self.crear_imagen(indice=1)
        self.crear_particula(primera)
        segunda = self.crear_imagen(indice=2)
        pendiente = self.crear_imagen(indice=3, estado="EN_COLA")
        error = self.crear_imagen(indice=4, estado="ERROR")
        otro_lote = self.crear_lote(self.muestra)
        ajena = self.crear_imagen(dataset=otro_lote, indice=5)
        self.crear_particula(ajena)
        url = f"/api/v1/datasets-analisis/{self.dataset.pk}/"
        respuesta = self.client.get(url + "reporte/")
        self.assertEqual(respuesta.status_code, 200)
        reporte = respuesta.data["results"]
        self.assertEqual(reporte["dataset"], self.client.get(url).data["results"])
        self.assertEqual(
            [i["id_analisis"] for i in reporte["dataset"]["analisis"]],
            [error.pk, pendiente.pk, segunda.pk, primera.pk],
        )
        self.assertEqual(
            reporte["details"],
            [
                self.client.get(f"/api/v1/analisis/{imagen.pk}/").data["results"]
                for imagen in (segunda, primera)
            ],
        )
        self.assertEqual(
            self.client.get(f"/api/v1/datasets-analisis/{otro_lote.pk}/reporte/").data["results"]["details"][0]["id_analisis"],
            ajena.pk,
        )

    def test_reporte_permisos_propietario_administrador_y_anonimo(self):
        self.crear_imagen()
        url = f"/api/v1/datasets-analisis/{self.dataset.pk}/reporte/"
        admin_url = f"/api/v1/admin/datasets-analisis/{self.dataset.pk}/reporte/"
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(admin_url).status_code, 403)
        otro = Usuario.objects.create_user(
            username="otro-reporte", email="otro-reporte@example.com",
            password="ClaveSegura2026!", nombres="Otro", apellidos="Usuario", fk_rol=self.rol,
        )
        self.client.force_authenticate(user=otro)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(admin_url).status_code, 403)
        admin = Usuario.objects.create_user(
            username="admin-reporte", email="admin-reporte@example.com",
            password="ClaveSegura2026!", nombres="Admin", apellidos="Usuario",
            fk_rol=Rol.objects.get_or_create(nombre="ADMINISTRADOR")[0],
        )
        self.client.force_authenticate(user=admin)
        self.assertEqual(self.client.get(url).status_code, 404)
        reporte = self.client.get(admin_url)
        self.assertEqual(reporte.status_code, 200)
        self.assertEqual(reporte.data["results"]["dataset"]["usuario"]["id_usuario"], self.usuario.pk)
        self.assertEqual(len(reporte.data["results"]["details"]), 1)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(admin_url).status_code, 401)

    def test_reporte_100_imagenes_con_particulas_casillas_media_sin_n_mas_uno(self):
        def crear_imagen_completa(indice):
            imagen = self.crear_imagen(indice=indice)
            casilla = Casilla.objects.create(
                fk_analisis=imagen, indice=1, etiqueta="C1",
                bbox_xyxy=[0, 0, 100, 100], confianza=0.9,
            )
            particula = self.crear_particula(imagen)
            particula.bbox_xyxy = [10, 10, 20, 20]
            particula.fk_casilla = casilla
            particula.save(update_fields=["bbox_xyxy", "fk_casilla"])
            MediaImagen.registrar(imagen, "ORIGINAL")
            MediaImagen.registrar(imagen, "ANOTADA")
            return imagen

        url = f"/api/v1/datasets-analisis/{self.dataset.pk}/reporte/"
        primera = crear_imagen_completa(1)
        with CaptureQueriesContext(connection) as consultas_una:
            self.assertEqual(self.client.get(url).status_code, 200)
        imagenes = [primera] + [crear_imagen_completa(i) for i in range(2, 101)]
        with CaptureQueriesContext(connection) as consultas_cien:
            respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        reporte = respuesta.data["results"]
        self.assertEqual(reporte["dataset"]["total_imagenes"], 100)
        self.assertEqual(reporte["dataset"]["total_particulas"], 100)
        self.assertEqual([d["id_analisis"] for d in reporte["details"]], [i.pk for i in reversed(imagenes)])
        for detalle in reporte["details"]:
            self.assertEqual(len(detalle["particulas"]), 1)
            self.assertEqual(detalle["casillas"][0]["cantidad_particulas"], 1)
            self.assertEqual(len(detalle["archivos_media"]), 2)
            self.assertNotIn("ruta_archivo", detalle["archivos_media"][0])
            self.assertIn("/api/v1/private-media/", detalle["ruta_imagen_original"])
        self.assertEqual(len(consultas_cien), len(consultas_una), "El reporte no debe provocar N+1")
        self.assertLessEqual(len(consultas_cien), 8)

    def test_nuevas_rutas_aparecen_en_swagger(self):
        esquema = self.client.get("/api/schema/", HTTP_ACCEPT="application/json").json()
        for ruta in (
            "/api/v1/datasets-analisis/",
            "/api/v1/datasets-analisis/{id}/",
            "/api/v1/admin/datasets-analisis/",
            "/api/v1/admin/datasets-analisis/{id}/",
            "/api/v1/datasets-analisis/{id}/reporte/",
            "/api/v1/admin/datasets-analisis/{id}/reporte/",
        ):
            self.assertIn(ruta, esquema["paths"])
