"""Cobertura aislada del servicio de entrenamiento sin ejecutar YOLO ni GPU.

Los ZIP, los pesos de prueba y el MEDIA_ROOT viven exclusivamente en temporales.
"""

import io
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings

from .models import Entrenamiento, Rol, Usuario
from .services.entrenamiento import (
    DatasetInvalidoError,
    _extraer_dataset,
    _guardar_metricas,
    activar_entrenamiento,
    ejecutar_entrenamiento,
    iniciar_entrenamiento,
    inspeccionar_dataset,
    validar_checkpoint,
)

CONFIG_YOLO = (
    "path: /equipo/ajeno\n"
    "download: https://example.invalid/dataset.zip\n"
    "train: images/train\n"
    "val: images/val\n"
    "names: [fibra, fragmento]\n"
)


def _zip_subido(nombre="dataset.zip", entradas=None):
    if entradas is None:
        entradas = {
            "data.yaml": CONFIG_YOLO,
            "images/train/ejemplo.JPG": b"imagen simulada",
            "labels/train/ejemplo.txt": "0 0.5 0.5 0.2 0.2\n",
        }
    flujo = io.BytesIO()
    with zipfile.ZipFile(flujo, "w") as comprimido:
        for ruta, contenido in entradas.items():
            comprimido.writestr(ruta, contenido)
    return SimpleUploadedFile(nombre, flujo.getvalue(), content_type="application/zip")


def _checkpoint_subido(nombre="modelo.pt", contenido="pesos de prueba"):
    flujo = io.BytesIO()
    with zipfile.ZipFile(flujo, "w") as comprimido:
        if contenido is not None:
            comprimido.writestr("archivo/data.pkl", contenido)
        else:
            comprimido.writestr("archivo/otro.txt", "sin pesos")
    return SimpleUploadedFile(nombre, flujo.getvalue())


class ValidacionArchivosEntrenamientoTests(SimpleTestCase):
    def test_checkpoint_acepta_zip_pytorch_y_reposiciona_cursor(self):
        archivo = _checkpoint_subido()
        validar_checkpoint(archivo)
        self.assertEqual(archivo.tell(), 0)

    def test_checkpoint_rechaza_extension_tamanos_y_estructura_incorrectos(self):
        casos = (
            (SimpleUploadedFile("modelo.zip", b"x"), ".pt"),
            (SimpleUploadedFile("modelo.pt", b""), "1 byte"),
            (SimpleUploadedFile("modelo.pt", b"no es zip"), "checkpoint PyTorch válido"),
            (_checkpoint_subido(contenido=None), "estructura"),
        )
        for archivo, mensaje in casos:
            with self.subTest(nombre=archivo.name, tamaño=archivo.size):
                with self.assertRaisesRegex(ValueError, mensaje):
                    validar_checkpoint(archivo)
        archivo = _checkpoint_subido()
        archivo.size = 151 * 1024 * 1024
        with self.assertRaisesRegex(ValueError, "150 MB"):
            validar_checkpoint(archivo)

    def test_checkpoint_rechaza_descompresion_excesiva_sin_cargar_pesos(self):
        archivo = _checkpoint_subido()
        metadatos = [SimpleNamespace(file_size=1024**3 + 1, filename="a/data.pkl")]
        with patch("zipfile.ZipFile.infolist", return_value=metadatos):
            with self.assertRaisesRegex(ValueError, "demasiados datos"):
                validar_checkpoint(archivo)
        self.assertEqual(archivo.tell(), 0)

    def test_zip_dataset_valido_cuenta_imagenes_y_reposiciona_cursor(self):
        archivo = _zip_subido()
        self.assertEqual(inspeccionar_dataset(archivo), 1)
        self.assertEqual(archivo.tell(), 0)

    def test_zip_dataset_rechaza_extension_tamanos_y_archivo_corrupto(self):
        casos = (
            (SimpleUploadedFile("datos.rar", b"x"), "ZIP"),
            (SimpleUploadedFile("datos.zip", b""), "250 MB"),
            (SimpleUploadedFile("datos.zip", b"no zip"), "dañado"),
        )
        for archivo, mensaje in casos:
            with self.subTest(nombre=archivo.name, tamaño=archivo.size):
                with self.assertRaisesRegex(DatasetInvalidoError, mensaje):
                    inspeccionar_dataset(archivo)
        archivo = _zip_subido()
        archivo.size = 251 * 1024 * 1024
        with self.assertRaisesRegex(DatasetInvalidoError, "250 MB"):
            inspeccionar_dataset(archivo)

    def test_zip_dataset_rechaza_requisitos_de_estructura_faltantes(self):
        base = {
            "data.yaml": CONFIG_YOLO,
            "images/train/m1.png": b"imagen",
            "labels/train/m1.txt": "0 0.5 0.5 0.2 0.2",
        }
        for campo, mensaje in (
            ("data.yaml", "data.yaml"),
            ("images/train/m1.png", "imágenes"),
            ("labels/train/m1.txt", "etiquetas YOLO"),
        ):
            with self.subTest(faltante=campo):
                archivo = _zip_subido(entradas={k: v for k, v in base.items() if k != campo})
                with self.assertRaisesRegex(DatasetInvalidoError, mensaje):
                    inspeccionar_dataset(archivo)
                self.assertEqual(archivo.tell(), 0)

    def test_zip_dataset_rechaza_rutas_inseguras_y_enlaces_simbolicos(self):
        original = {
            "data.yaml": CONFIG_YOLO,
            "images/train/m1.png": b"imagen",
            "labels/train/m1.txt": "0 0.5 0.5 0.2 0.2",
        }
        for ruta in ("../salida.txt", "/absoluta.txt", "C:/externo.txt", "..\\escape.txt"):
            with self.subTest(ruta=ruta):
                archivo = _zip_subido(entradas={**original, ruta: "x"})
                with self.assertRaisesRegex(DatasetInvalidoError, "rutas inseguras"):
                    inspeccionar_dataset(archivo)

        enlace = zipfile.ZipInfo("labels/symlink.txt")
        enlace.create_system = 3
        enlace.external_attr = 0o120777 << 16
        flujo = io.BytesIO()
        with zipfile.ZipFile(flujo, "w") as z:
            for nombre, dato in original.items():
                z.writestr(nombre, dato)
            z.writestr(enlace, "../otro")
        archivo = SimpleUploadedFile("datos.zip", flujo.getvalue())
        with self.assertRaisesRegex(DatasetInvalidoError, "rutas inseguras"):
            inspeccionar_dataset(archivo)

    def test_zip_dataset_rechaza_yml_malformado_y_clases_incompatibles(self):
        for yaml_invalido, mensaje in (
            (b"\xff", "no es válido"),
            ("[]", "debe definir"),
            ("train: images/train\nval: images/val", "debe definir"),
            ("train: images/train\nval: images/val\nnames: [persona, auto]", "clases"),
        ):
            with self.subTest(yaml=yaml_invalido):
                archivo = _zip_subido(entradas={
                    "data.yml": yaml_invalido,
                    "images/train/m1.jpg": b"imagen",
                    "labels/train/m1.txt": "0 0.5 0.5 0.2 0.2",
                })
                with self.assertRaisesRegex(DatasetInvalidoError, mensaje):
                    inspeccionar_dataset(archivo)

    def test_zip_dataset_rechaza_metadatos_de_tamano_descomprimido_excesivo(self):
        archivo = _zip_subido()
        metadatos = [SimpleNamespace(file_size=2 * 1024**3 + 1)]
        with patch("zipfile.ZipFile.infolist", return_value=metadatos):
            with self.assertRaisesRegex(DatasetInvalidoError, "demasiados archivos"):
                inspeccionar_dataset(archivo)
        self.assertEqual(archivo.tell(), 0)

    def test_extraer_dataset_normaliza_path_y_elimina_download(self):
        archivo = _zip_subido()
        fake_entrenamiento = SimpleNamespace(fk_dataset=SimpleNamespace(archivo=archivo))
        with tempfile.TemporaryDirectory() as temporal:
            configuracion = _extraer_dataset(fake_entrenamiento, Path(temporal) / "dataset")
            self.assertEqual(configuracion.name, "data.yaml")
            datos = yaml.safe_load(configuracion.read_text(encoding="utf-8"))
            self.assertEqual(datos["path"], str(configuracion.parent.resolve()))
            self.assertNotIn("download", datos)
            self.assertEqual(datos["train"], "images/train")
            self.assertTrue((configuracion.parent / "images/train/ejemplo.JPG").is_file())

    def test_extraer_dataset_sin_configuracion_es_error(self):
        archivo = _zip_subido(entradas={"images/train/m1.jpg": b"imagen"})
        fake_entrenamiento = SimpleNamespace(fk_dataset=SimpleNamespace(archivo=archivo))
        with tempfile.TemporaryDirectory() as temporal:
            with self.assertRaisesRegex(DatasetInvalidoError, "después de extraer"):
                _extraer_dataset(fake_entrenamiento, Path(temporal) / "dataset")

    def test_guardar_metricas_redondea_valores_y_acepta_resultado_vacio(self):
        self.assertEqual(_guardar_metricas(None), {})
        self.assertEqual(_guardar_metricas(SimpleNamespace(results_dict={})), {})
        self.assertEqual(
            _guardar_metricas(SimpleNamespace(results_dict={"precision": 0.123456789, 7: "0.5"})),
            {"precision": 0.123457, "7": 0.5},
        )


class EjecucionEntrenamientoAisladaTests(TestCase):
    def setUp(self):
        rol = Rol.objects.create(nombre="INVESTIGADOR")
        usuario = Usuario.objects.create_user(
            username="train-unit", email="train-unit@example.invalid", password="Test2026!",
            nombres="Unidad", apellidos="Prueba", fk_rol=rol,
        )
        self.entrenamiento = Entrenamiento.objects.create(
            fk_usuario=usuario, nombre="Entrenamiento unitario", version="v-test",
            epocas_totales=3, estado="EN_COLA", origen="ENTRENADO",
        )
        self.temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporal.cleanup)
        settings_media = override_settings(MEDIA_ROOT=self.temporal.name)
        settings_media.enable()
        self.addCleanup(settings_media.disable)

    def test_ejecucion_simulada_guarda_best_metricas_y_progreso_de_epocas(self):
        best = Path(self.temporal.name) / "best.pt"
        best.write_bytes(b"pesos falsos para verificar persistencia")
        modelo = Mock()
        modelo.trainer.best = str(best)
        callbacks = {}

        def guardar_callback(evento, funcion):
            callbacks[evento] = funcion

        def entrenar(**kwargs):
            self.assertEqual(kwargs["epochs"], 3)
            self.assertEqual(kwargs["name"], "yolo")
            callbacks["on_train_epoch_end"](SimpleNamespace(epoch=1))
            self.assertEqual(
                Entrenamiento.objects.get(pk=self.entrenamiento.pk).epoca_actual, 2,
            )
            callbacks["on_train_epoch_end"](SimpleNamespace(epoch=99))
            self.assertEqual(
                Entrenamiento.objects.get(pk=self.entrenamiento.pk).epoca_actual, 3,
            )
            return SimpleNamespace(results_dict={"metric": 0.123456789})

        modelo.add_callback.side_effect = guardar_callback
        modelo.train.side_effect = entrenar
        with (
            patch("ultralytics.YOLO", return_value=modelo) as constructor,
            patch(
                "apps.api.services.entrenamiento._extraer_dataset",
                return_value=Path(self.temporal.name) / "data.yaml",
            ),
            patch("apps.api.services.entrenamiento.close_old_connections") as close,
        ):
            ejecutar_entrenamiento(self.entrenamiento.pk)

        actual = Entrenamiento.objects.get(pk=self.entrenamiento.pk)
        self.assertEqual(actual.estado, "COMPLETADO")
        self.assertEqual(actual.epoca_actual, 3)
        self.assertEqual(actual.metricas, {"metric": 0.123457})
        self.assertIsNotNone(actual.fecha_fin)
        self.assertTrue(actual.ruta_modelo.name.endswith("v-test-best.pt"))
        with actual.ruta_modelo.open("rb") as archivo:
            self.assertEqual(archivo.read(), best.read_bytes())
        self.assertEqual(constructor.call_count, 1)
        self.assertEqual(close.call_count, 2)

    def test_entrenamiento_sin_best_pt_persiste_estado_error(self):
        modelo = Mock()
        modelo.trainer.best = str(Path(self.temporal.name) / "faltante.pt")
        modelo.train.return_value = SimpleNamespace(results_dict={"metric": 0.9})
        with (
            patch("ultralytics.YOLO", return_value=modelo),
            patch("apps.api.services.entrenamiento._extraer_dataset", return_value=Path("data.yaml")),
            patch("apps.api.services.entrenamiento.close_old_connections") as close,
        ):
            ejecutar_entrenamiento(self.entrenamiento.pk)
        actual = Entrenamiento.objects.get(pk=self.entrenamiento.pk)
        self.assertEqual(actual.estado, "ERROR")
        self.assertIn("sin generar best.pt", actual.error)
        self.assertFalse(actual.ruta_modelo.name)
        self.assertIsNotNone(actual.fecha_fin)
        self.assertEqual(close.call_count, 2)

    def test_error_entrenando_no_escapa_y_mensaje_se_trunca(self):
        error_extenso = "fallo-controlado-" * 200
        with (
            patch("ultralytics.YOLO", side_effect=RuntimeError(error_extenso)),
            patch("apps.api.services.entrenamiento._extraer_dataset", return_value=Path("data.yaml")),
            patch("apps.api.services.entrenamiento.close_old_connections") as close,
        ):
            ejecutar_entrenamiento(self.entrenamiento.pk)
        actual = Entrenamiento.objects.get(pk=self.entrenamiento.pk)
        self.assertEqual(actual.estado, "ERROR")
        self.assertEqual(len(actual.error), 2000)
        self.assertTrue(actual.error.startswith("fallo-controlado"))
        self.assertEqual(close.call_count, 2)

    def test_iniciar_entrenamiento_crea_hilo_daemon_sin_ejecutarlo(self):
        with patch("apps.api.services.entrenamiento.threading.Thread") as hilo:
            iniciar_entrenamiento(self.entrenamiento)
        self.assertEqual(hilo.call_args.kwargs["target"], ejecutar_entrenamiento)
        self.assertEqual(hilo.call_args.kwargs["args"], (self.entrenamiento.pk,))
        self.assertEqual(hilo.call_args.kwargs["name"], f"entrenamiento-{self.entrenamiento.pk}")
        self.assertTrue(hilo.call_args.kwargs["daemon"])
        hilo.return_value.start.assert_called_once_with()

    def test_activar_entrenamiento_delega_al_catalogo(self):
        with patch("apps.api.services.modelos.activar_modelo") as activar:
            activar_entrenamiento(self.entrenamiento)
        activar.assert_called_once_with(f"importado-{self.entrenamiento.pk}")
        self.assertTrue(self.entrenamiento.activo)
