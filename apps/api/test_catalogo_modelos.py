"""Catálogo YOLO preentrenado: permisos, migración, cambios y workers Celery."""

import importlib
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.db import connection
from django.test import override_settings
from rest_framework.test import APITestCase

from .models import Analisis, ConfiguracionModelos, Entrenamiento, Muestra, Rol, Usuario
from .services.inferencia import ServicioYOLO
from .test_admin import checkpoint_zip
from .tests import imagen_prueba


class CatalogoModelosTests(APITestCase):
    def setUp(self):
        self.rol_admin, _ = Rol.objects.get_or_create(nombre="ADMINISTRADOR")
        self.rol_investigador, _ = Rol.objects.get_or_create(nombre="INVESTIGADOR")
        self.admin = Usuario.objects.create_user(
            username="admin-catalogo", email="admin-catalogo@example.com",
            password="ClaveSegura2026!", nombres="Admin", apellidos="Catalogo",
            fk_rol=self.rol_admin,
        )
        self.investigador = Usuario.objects.create_user(
            username="usuario-catalogo", email="usuario-catalogo@example.com",
            password="ClaveSegura2026!", nombres="Usuario", apellidos="Catalogo",
            fk_rol=self.rol_investigador,
        )
        self.client.force_authenticate(user=self.admin)
        self.temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporal.cleanup)
        self.default = Path(self.temporal.name) / "default.pt"
        self.default.write_bytes(b"pesos de prueba, validacion mock")
        configuracion_prueba = override_settings(
            MEDIA_ROOT=self.temporal.name,
            MODEL_PATH=self.default,
            MODEL_VERSION="original-v1",
            MODEL_SHA256="",
        )
        configuracion_prueba.enable()
        self.addCleanup(configuracion_prueba.disable)

    def importar(self, version="importado-v2", nombre="Segundo modelo"):
        respuesta = self.client.post(
            "/api/v1/admin/modelos/importar/",
            {"version": version, "nombre": nombre, "archivo": checkpoint_zip()},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.data)
        return Entrenamiento.objects.get(pk=respuesta.data["results"]["id_entrenamiento"])

    def activar(self, modelo_id):
        with patch("apps.api.services.entrenamiento.comprobar_modelo") as comprobar:
            respuesta = self.client.post(f"/api/v1/admin/modelos/{modelo_id}/activar/")
        self.assertEqual(respuesta.status_code, 200, respuesta.data)
        comprobar.assert_called_once()
        return respuesta.data["results"]

    def test_catalogo_incluye_default_e_importado_ya_entrenado(self):
        inicial = self.client.get("/api/v1/admin/modelos/")
        self.assertEqual(inicial.status_code, 200, inicial.data)
        self.assertEqual(len(inicial.data["results"]), 1)
        predeterminado = inicial.data["results"][0]
        self.assertEqual(predeterminado["id"], "predeterminado")
        self.assertEqual(predeterminado["version"], "original-v1")
        self.assertTrue(predeterminado["activo"])
        self.assertTrue(predeterminado["disponible"])

        with patch("apps.api.views.iniciar_entrenamiento") as entrenamiento:
            importado = self.importar()
        entrenamiento.assert_not_called()
        self.assertIsNone(importado.fk_dataset_id)
        self.assertEqual(importado.epocas_totales, 0)
        self.assertEqual(importado.origen, "IMPORTADO")
        resultado = self.client.get("/api/v1/admin/modelos/").data["results"]
        self.assertEqual(len(resultado), 2)
        otro = resultado[1]
        self.assertEqual(otro["id"], f"importado-{importado.pk}")
        self.assertEqual(otro["nombre"], "Segundo modelo")
        self.assertEqual(otro["version"], "importado-v2")
        self.assertTrue(otro["disponible"])
        self.assertFalse(otro["activo"])
        self.assertEqual(otro["origen"], "IMPORTADO")

    def test_activate_imported_default_imported_updates_postgres_and_selector(self):
        importado = self.importar()
        id_importado = f"importado-{importado.pk}"
        elegido = self.activar(id_importado)
        self.assertTrue(elegido["activo"])
        self.assertTrue(Entrenamiento.objects.get(pk=importado.pk).activo)
        self.assertFalse(ConfiguracionModelos.objects.get(pk=1).predeterminado_activo)
        path, version, firma, _ = ServicioYOLO._checkpoint_activo()
        self.assertEqual(path, Path(importado.ruta_modelo.path))
        self.assertEqual(version, "importado-v2")
        self.assertEqual(firma, f"activado:{importado.pk}")
        self.assertEqual(self.client.get("/api/v1/admin/modelo/").data["results"]["id"], id_importado)

        self.activar("predeterminado")
        importado.refresh_from_db()
        self.assertFalse(importado.activo)
        self.assertTrue(ConfiguracionModelos.objects.get(pk=1).predeterminado_activo)
        self.assertEqual(ServicioYOLO._checkpoint_activo()[0], self.default)
        elegido = self.activar(id_importado)
        self.assertTrue(elegido["activo"])
        self.assertFalse(self.client.get("/api/v1/admin/modelos/").data["results"][0]["activo"])

    def test_renombrar_y_versionar_ambos_persiste_y_no_toca_pesos_ni_historial(self):
        importado = self.importar()
        self.activar(f"importado-{importado.pk}")
        muestra = Muestra.objects.create(
            fk_usuario=self.investigador, codigo="MODELO-HISTORICO-001",
            punto_monitoreo="Arequipa", fecha_colecta=date(2026, 11, 6),
        )
        analisis = Analisis.objects.create(
            fk_usuario=self.investigador, fk_muestra=muestra, modelo_version=importado.version,
            canal_led="BLANCO", ruta_imagen_original="analisis/originales/historico.png",
            estado="COMPLETADO",
        )
        archivo_original = importado.ruta_modelo.name

        respuesta = self.client.patch(
            f"/api/v1/admin/modelos/importado-{importado.pk}/",
            {"nombre": "Modelo actualizado", "version": "nuevo-v3"}, format="json",
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.data)
        self.assertEqual(respuesta.data["results"]["nombre"], "Modelo actualizado")
        importado.refresh_from_db()
        self.assertEqual(importado.ruta_modelo.name, archivo_original)
        self.assertEqual(importado.version, "nuevo-v3")
        self.assertEqual(ServicioYOLO._checkpoint_activo()[1], "nuevo-v3")
        analisis.refresh_from_db()
        self.assertEqual(analisis.modelo_version, "importado-v2")

        predeterminado = self.client.patch(
            "/api/v1/admin/modelos/predeterminado/",
            {"nombre": "Modelo oficial", "version": "oficial-v5"}, format="json",
        )
        self.assertEqual(predeterminado.status_code, 200, predeterminado.data)
        self.assertEqual(predeterminado.data["results"]["nombre"], "Modelo oficial")
        self.assertEqual(predeterminado.data["results"]["version"], "oficial-v5")
        self.assertEqual(self.default.read_bytes(), b"pesos de prueba, validacion mock")
        self.activar("predeterminado")
        self.assertEqual(ServicioYOLO._checkpoint_activo()[1], "oficial-v5")
        self.assertEqual(self.client.get("/api/v1/admin/modelo/").data["results"]["nombre"], "Modelo oficial")
        self.assertEqual(self.client.get("/api/v1/admin/modelos/").data["results"][0]["version"], "oficial-v5")

    def test_modelo_importado_version_repetida_con_predeterminado_es_invalida(self):
        respuesta = self.client.post(
            "/api/v1/admin/modelos/importar/",
            {"archivo": checkpoint_zip(), "version": "original-v1"},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(Entrenamiento.objects.count(), 0)

    def test_rechaza_nombres_blancos_versiones_invalidas_y_duplicadas(self):
        importado = self.importar()
        pruebas = [
            (f"importado-{importado.pk}", {"nombre": " "}),
            (f"importado-{importado.pk}", {"version": "version con espacios"}),
            (f"importado-{importado.pk}", {"version": "original-v1"}),
            ("predeterminado", {"version": "importado-v2"}),
            ("predeterminado", {}),
        ]
        for ident, cambio in pruebas:
            with self.subTest(modelo_id=ident, datos=cambio):
                respuesta = self.client.patch(f"/api/v1/admin/modelos/{ident}/", cambio, format="json")
                self.assertEqual(respuesta.status_code, 400, respuesta.data)
        self.assertEqual(Entrenamiento.objects.get(pk=importado.pk).version, "importado-v2")

    def test_default_inexistente_no_reemplaza_seleccion_actual(self):
        importado = self.importar()
        self.activar(f"importado-{importado.pk}")
        with override_settings(MODEL_PATH=Path(self.temporal.name) / "no-existe.pt"):
            disponible = self.client.get("/api/v1/admin/modelos/").data["results"][0]
            self.assertFalse(disponible["disponible"])
            intento = self.client.post("/api/v1/admin/modelos/predeterminado/activar/")
            self.assertEqual(intento.status_code, 400, intento.data)
            self.assertTrue(Entrenamiento.objects.get(pk=importado.pk).activo)
            self.assertFalse(ConfiguracionModelos.objects.get(pk=1).predeterminado_activo)
            self.assertEqual(ServicioYOLO._checkpoint_activo()[1], "importado-v2")

    def test_checkpoint_danado_no_desactiva_el_modelo_actual(self):
        importado = self.importar()
        self.activar(f"importado-{importado.pk}")
        with patch(
            "apps.api.services.entrenamiento.comprobar_modelo",
            side_effect=RuntimeError("checkpoint incompatible"),
        ):
            respuesta = self.client.post("/api/v1/admin/modelos/predeterminado/activar/")
        self.assertEqual(respuesta.status_code, 400, respuesta.data)
        self.assertTrue(Entrenamiento.objects.get(pk=importado.pk).activo)
        self.assertFalse(ConfiguracionModelos.objects.get(pk=1).predeterminado_activo)

    def test_solo_administrador_y_validacion_de_ids(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get("/api/v1/admin/modelos/").status_code, 401)
        self.client.force_authenticate(user=self.investigador)
        for metodo, ruta, body in (
            ("get", "/api/v1/admin/modelos/", None),
            ("patch", "/api/v1/admin/modelos/predeterminado/", {"nombre": "Ajeno"}),
            ("post", "/api/v1/admin/modelos/predeterminado/activar/", {}),
        ):
            with self.subTest(ruta=ruta):
                respuesta = getattr(self.client, metodo)(ruta, body, format="json")
                self.assertEqual(respuesta.status_code, 403)
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(self.client.patch("/api/v1/admin/modelos/importado-9999/", {"nombre": "X"}, format="json").status_code, 404)
        self.assertEqual(self.client.post("/api/v1/admin/modelos/ruta-privada/activar/").status_code, 404)

    def test_legacy_activacion_usa_catalogo_y_seleccion_global(self):
        importado = self.importar()
        self.activar(f"importado-{importado.pk}")
        self.activar("predeterminado")
        with patch("apps.api.services.entrenamiento.comprobar_modelo"):
            respuesta = self.client.post(
                f"/api/v1/admin/entrenamientos/{importado.pk}/activar/"
            )
        self.assertEqual(respuesta.status_code, 200, respuesta.data)
        self.assertFalse(ConfiguracionModelos.objects.get(pk=1).predeterminado_activo)
        self.assertTrue(Entrenamiento.objects.get(pk=importado.pk).activo)

    def test_worker_relee_seleccion_version_y_recarga_sin_reiniciar(self):
        importado = self.importar()
        worker = ServicioYOLO()
        with patch("ultralytics.YOLO") as yolo:
            worker._cargar()
            self.assertEqual(worker._version, "original-v1")
            self.activar(f"importado-{importado.pk}")
            worker._cargar()
            self.assertEqual(worker._version, "importado-v2")
            self.client.patch(
                f"/api/v1/admin/modelos/importado-{importado.pk}/",
                {"version": "editado-v3"}, format="json",
            )
            worker._cargar()
            self.assertEqual(worker._version, "editado-v3")
            self.activar("predeterminado")
            worker._cargar()
            self.assertEqual(worker._version, "original-v1")
        self.assertEqual(yolo.call_count, 4)

    @override_settings(ANALISIS_ASINCRONO=True)
    @patch("apps.api.views.procesar_imagen.apply_async")
    def test_en_cola_muestra_version_seleccionada_sin_entrenar(self, publicar):
        importado = self.importar()
        self.activar(f"importado-{importado.pk}")
        muestra = Muestra.objects.create(
            fk_usuario=self.investigador,
            codigo="COLA-MODELO-001",
            punto_monitoreo="Laboratorio",
            fecha_colecta=date(2026, 11, 6),
        )
        self.client.force_authenticate(user=self.investigador)
        respuesta = self.client.post(
            "/api/v1/analisis/",
            {"muestra_id": muestra.pk, "imagen": imagen_prueba()},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, 202, respuesta.data)
        self.assertEqual(respuesta.data["results"]["modelo_version"], "importado-v2")
        self.assertEqual(Analisis.objects.get().modelo_version, "importado-v2")
        publicar.assert_called_once()

    def test_migracion_conserva_checkpoint_importado_activo(self):
        importado = self.importar()
        Entrenamiento.objects.filter(pk=importado.pk).update(activo=True)
        ConfiguracionModelos.objects.all().delete()
        migracion = importlib.import_module(
            "apps.api.migrations.0009_configuracionmodelos_entrenamiento_nombre"
        )
        migracion.preservar_modelo_activo(apps, SimpleNamespace(connection=connection))
        configuracion = ConfiguracionModelos.objects.get(pk=1)
        self.assertFalse(configuracion.predeterminado_activo)
        self.assertTrue(Entrenamiento.objects.get(pk=importado.pk).activo)

    def test_schema_incluye_endpoints_catalogo(self):
        esquema = self.client.get("/api/schema/", HTTP_ACCEPT="application/json").json()
        for ruta in (
            "/api/v1/admin/modelos/",
            "/api/v1/admin/modelos/{modelo_id}/",
            "/api/v1/admin/modelos/{modelo_id}/activar/",
        ):
            self.assertIn(ruta, esquema["paths"])
