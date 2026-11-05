import io
import tempfile
import zipfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from .models import Dataset, Entrenamiento, Rol, Usuario


def dataset_zip():
    contenido = io.BytesIO()
    with zipfile.ZipFile(contenido, "w") as archivo:
        archivo.writestr("data.yaml", "path: .\ntrain: images/train\nval: images/val\nnames: [fibra, fragmento]\n")
        archivo.writestr("images/train/ejemplo.jpg", b"imagen-de-prueba")
        archivo.writestr("labels/train/ejemplo.txt", "0 0.5 0.5 0.2 0.2\n")
    contenido.seek(0)
    return SimpleUploadedFile("dataset.zip", contenido.read(), content_type="application/zip")


def checkpoint_zip(nombre="best.pt"):
    contenido = io.BytesIO()
    with zipfile.ZipFile(contenido, "w") as archivo:
        archivo.writestr("best/data.pkl", b"checkpoint-test")
    return SimpleUploadedFile(nombre, contenido.getvalue(), content_type="application/octet-stream")


class AdministracionTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.rol_admin, _ = Rol.objects.get_or_create(nombre="ADMINISTRADOR")
        self.rol_investigador, _ = Rol.objects.get_or_create(nombre="INVESTIGADOR")
        self.admin = Usuario.objects.create_user(
            username="admin",
            email="admin@example.com",
            password="AdminSeguro2026!",
            nombres="Admin",
            apellidos="Principal",
            fk_rol=self.rol_admin,
        )
        self.investigador = Usuario.objects.create_user(
            username="investigador",
            email="investigador@example.com",
            password="ClaveSegura2026!",
            nombres="Investigador",
            apellidos="Prueba",
            fk_rol=self.rol_investigador,
        )

    def autenticar(self, usuario, password):
        respuesta = self.client.post(
            "/api/v1/auth/token/",
            {"email": usuario.email, "password": password},
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {respuesta.data['results']['access']}")

    def autenticar_admin(self):
        self.autenticar(self.admin, "AdminSeguro2026!")

    def test_investigador_no_puede_entrar_a_administracion(self):
        self.autenticar(self.investigador, "ClaveSegura2026!")
        self.assertEqual(self.client.get("/api/v1/admin/usuarios/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/v1/admin/modelo/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post(
                "/api/v1/admin/modelos/importar/",
                {"version": "v2", "archivo": checkpoint_zip()},
                format="multipart",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_admin_crea_y_actualiza_usuario(self):
        self.autenticar_admin()
        respuesta = self.client.post(
            "/api/v1/admin/usuarios/",
            {
                "nombre_completo": "Nueva Investigadora",
                "username": "nueva",
                "email": "nueva@example.com",
                "password": "ClaveNueva2026!",
                "rol": "INVESTIGADOR",
                "activo": True,
            },
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED, respuesta.data)
        usuario_id = respuesta.data["results"]["id_usuario"]
        respuesta = self.client.patch(
            f"/api/v1/admin/usuarios/{usuario_id}/",
            {"nombre_completo": "Nueva Investigadora", "rol": "INVITADO", "activo": False},
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK, respuesta.data)
        self.assertEqual(respuesta.data["results"]["rol"], "INVITADO")
        self.assertFalse(respuesta.data["results"]["activo"])

    def test_admin_no_puede_desactivarse(self):
        self.autenticar_admin()
        respuesta = self.client.patch(
            f"/api/v1/admin/usuarios/{self.admin.pk}/",
            {"nombre_completo": "Admin Principal", "rol": "ADMINISTRADOR", "activo": False},
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_400_BAD_REQUEST)

    def test_registra_dataset_zip_y_cuenta_imagenes(self):
        self.autenticar_admin()
        respuesta = self.client.post(
            "/api/v1/admin/datasets/",
            {
                "nombre": "microplasticos",
                "version": "v-test",
                "descripcion": "Dataset de prueba",
                "archivo": dataset_zip(),
            },
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED, respuesta.data)
        self.assertEqual(respuesta.data["results"]["total_imagenes"], 1)
        self.assertEqual(Dataset.objects.count(), 1)

    @patch("apps.api.views.iniciar_entrenamiento")
    def test_crea_trabajo_de_entrenamiento_persistente(self, iniciar):
        self.autenticar_admin()
        respuesta = self.client.post(
            "/api/v1/admin/datasets/",
            {"nombre": "microplasticos", "version": "v-test", "archivo": dataset_zip()},
            format="multipart",
        )
        dataset_id = respuesta.data["results"]["id_dataset"]
        respuesta = self.client.post(
            "/api/v1/admin/entrenamientos/",
            {"dataset_id": dataset_id, "epocas": 2},
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_202_ACCEPTED, respuesta.data)
        self.assertEqual(respuesta.data["results"]["estado"], "EN_COLA")
        self.assertEqual(Entrenamiento.objects.get().epocas_totales, 2)
        iniciar.assert_called_once()

    def test_importa_version_pt_y_la_activa_sin_perder_la_seleccion(self):
        self.autenticar_admin()
        with tempfile.TemporaryDirectory() as temp, override_settings(MEDIA_ROOT=temp):
            respuesta = self.client.post(
                "/api/v1/admin/modelos/importar/",
                {"version": "yolo11-mp-v2", "archivo": checkpoint_zip()},
                format="multipart",
            )
            self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED, respuesta.data)
            resultado = respuesta.data["results"]
            self.assertEqual(resultado["origen"], "IMPORTADO")
            self.assertIsNone(resultado["dataset"])
            self.assertFalse(resultado["activo"])
            modelo = Entrenamiento.objects.get(pk=resultado["id_entrenamiento"])
            self.assertTrue(modelo.ruta_modelo.storage.exists(modelo.ruta_modelo.name))

            with patch("apps.api.services.entrenamiento.comprobar_modelo") as comprobar:
                activacion = self.client.post(
                    f"/api/v1/admin/entrenamientos/{modelo.pk}/activar/"
                )
                self.assertEqual(activacion.status_code, status.HTTP_200_OK, activacion.data)
                comprobar.assert_called_once()

            self.assertTrue(Entrenamiento.objects.get(pk=modelo.pk).activo)
            actual = self.client.get("/api/v1/admin/modelo/")
            self.assertEqual(actual.data["results"]["version"], "yolo11-mp-v2")
            self.assertEqual(actual.data["results"]["origen"], "IMPORTADO")

            from .services.inferencia import ServicioYOLO
            ruta, version, firma, _ = ServicioYOLO._checkpoint_activo()
            self.assertEqual(version, "yolo11-mp-v2")
            self.assertEqual(firma, f"activado:{modelo.pk}")
            self.assertEqual(str(ruta), modelo.ruta_modelo.path)

    def test_rechaza_pesos_falsos_version_duplicada_y_extension_incorrecta(self):
        self.autenticar_admin()
        with tempfile.TemporaryDirectory() as temp, override_settings(MEDIA_ROOT=temp):
            base = "/api/v1/admin/modelos/importar/"
            falso = SimpleUploadedFile("best.pt", b"no-pytorch", content_type="application/octet-stream")
            self.assertEqual(self.client.post(base, {"version": "v2", "archivo": falso}, format="multipart").status_code, 400)
            self.assertEqual(self.client.post(base, {"version": "v2", "archivo": checkpoint_zip("best.zip")}, format="multipart").status_code, 400)
            creado = self.client.post(base, {"version": "v2", "archivo": checkpoint_zip()}, format="multipart")
            self.assertEqual(creado.status_code, 201, creado.data)
            duplicado = self.client.post(base, {"version": "v2", "archivo": checkpoint_zip()}, format="multipart")
            self.assertEqual(duplicado.status_code, 400)
            self.assertEqual(Entrenamiento.objects.count(), 1)
