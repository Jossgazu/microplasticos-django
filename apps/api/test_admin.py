import io
import zipfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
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
