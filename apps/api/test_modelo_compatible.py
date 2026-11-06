"""Valida variantes YOLO detect/segment sin confundir tipo de tarea con formato."""

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APITestCase

from .models import Entrenamiento, Rol, Usuario
from .services.clases_yolo import clase_forma_yolo, validar_clases_forma
from .services.entrenamiento import (
    DatasetInvalidoError,
    comprobar_modelo,
    inspeccionar_dataset,
)


class CompatibilidadYOLOTests(SimpleTestCase):
    def test_formas_dos_clases_y_tercera_fibra_azul(self):
        for names in (
            {0: "fibra", 1: "fragmento"},
            {0: "Fibra", 1: "Fibra Azul", 2: "Fragmento"},
            ["fiber", "blue_fiber", "fragment"],
        ):
            with self.subTest(names=names):
                validar_clases_forma(names)
        self.assertEqual(clase_forma_yolo("Fibra_Azul"), "fibra")
        self.assertEqual(clase_forma_yolo("blue-fiber"), "fibra")
        self.assertEqual(clase_forma_yolo("FRAGMENTO"), "fragmento")

    def test_acepta_yolo_de_deteccion_y_segmentacion(self):
        for task in ("detect", "segment"):
            with self.subTest(task=task):
                with patch("ultralytics.YOLO") as modelo:
                    modelo.return_value = SimpleNamespace(
                        task=task, names={0: "fibra", 1: "fibra azul", 2: "fragmento"}
                    )
                    comprobar_modelo(Path("/pesos/de-prueba.pt"))
                    modelo.assert_called_once()

    def test_rechaza_tareas_incompatibles_y_etiquetas_no_reconocidas(self):
        for task in ("classify", "pose", "obb"):
            with self.subTest(task=task), patch("ultralytics.YOLO") as modelo:
                modelo.return_value = SimpleNamespace(
                    task=task, names={0: "fibra", 1: "fragmento"}
                )
                with self.assertRaisesRegex(ValueError, "detección o segmentación"):
                    comprobar_modelo(Path("/pesos/de-prueba.pt"))
        with patch("ultralytics.YOLO") as modelo:
            modelo.return_value = SimpleNamespace(
                task="detect", names={0: "persona", 1: "coche"}
            )
            with self.assertRaisesRegex(ValueError, "clases compatibles"):
                comprobar_modelo(Path("/pesos/de-prueba.pt"))

    def test_dataset_tres_clases_compatible_con_el_notebook(self):
        with io.BytesIO() as out:
            with zipfile.ZipFile(out, "w") as z:
                z.writestr(
                    "data.yaml",
                    "train: images/train\nval: images/val\nnames: [fibra, fibra azul, fragmento]\n",
                )
                z.writestr("images/train/m1.jpg", b"imagen")
                z.writestr("labels/train/m1.txt", "1 0.5 0.5 0.1 0.2\n")
            archivo = SimpleUploadedFile("dataset.zip", out.getvalue())
            self.assertEqual(inspeccionar_dataset(archivo), 1)

    def test_dataset_clases_incompatibles_se_rechaza(self):
        with io.BytesIO() as out:
            with zipfile.ZipFile(out, "w") as z:
                z.writestr(
                    "data.yaml",
                    "train: images/train\nval: images/val\nnames: [persona, auto]\n",
                )
                z.writestr("images/train/m1.jpg", b"imagen")
                z.writestr("labels/train/m1.txt", "0 0.5 0.5 0.1 0.2\n")
            archivo = SimpleUploadedFile("dataset.zip", out.getvalue())
            with self.assertRaises(DatasetInvalidoError):
                inspeccionar_dataset(archivo)

    def test_checkpoint_real_ya_incluido_en_el_repositorio(self):
        checkpoint = Path(__file__).resolve().parents[2] / "modelos" / "best.pt"
        if not checkpoint.exists():
            self.skipTest("El checkpoint opcional no forma parte de este entorno.")
        comprobar_modelo(checkpoint)


class ImportacionYActivacionRealTests(APITestCase):
    def test_importar_y_activar_checkpoint_real_como_nuevo_estandar(self):
        checkpoint = Path(__file__).resolve().parents[2] / "modelos" / "best.pt"
        if not checkpoint.exists():
            self.skipTest("Checkpoint real no disponible en este entorno.")
        rol = Rol.objects.create(nombre="ADMINISTRADOR")
        admin = Usuario.objects.create_user(
            username="admin-modelo-qa",
            email="admin-modelo@example.invalid",
            password="ClaveSegura2026!",
            nombres="Administrador",
            apellidos="QA",
            fk_rol=rol,
        )
        self.client.force_authenticate(user=admin)
        import tempfile

        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            importacion = self.client.post(
                "/api/v1/admin/modelos/importar/",
                {
                    "version": "estandar-yolo-qa",
                    "archivo": SimpleUploadedFile(
                        checkpoint.name, checkpoint.read_bytes(),
                        content_type="application/octet-stream",
                    ),
                },
                format="multipart",
            )
            self.assertEqual(importacion.status_code, 201, importacion.data)
            pk = importacion.data["results"]["id_entrenamiento"]
            self.assertFalse(Entrenamiento.objects.get(pk=pk).activo)

            activacion = self.client.post(
                f"/api/v1/admin/entrenamientos/{pk}/activar/",
            )
            self.assertEqual(activacion.status_code, 200, activacion.data)
            self.assertTrue(Entrenamiento.objects.get(pk=pk).activo)
            actual = self.client.get("/api/v1/admin/modelo/")
            self.assertEqual(actual.status_code, 200)
            self.assertEqual(actual.data["results"]["version"], "estandar-yolo-qa")
            self.assertEqual(actual.data["results"]["origen"], "IMPORTADO")
