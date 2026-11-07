"""Regresión local de elevación de privilegios (mass assignment, JWT, BOLA).

No crea ni modifica cuentas de producción. Ejecuta requests HTTP sobre la
base de pruebas de Django con usuarios ficticios y CSRF real.
"""
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Rol, Usuario


FRONTEND = "https://microplasticosveee.netlify.app"
CLAVE = "ClaveSegura2026!"
API_AUTH = "/api/v1/auth/"


@override_settings(
    CSRF_COOKIE_SECURE=True,
    CSRF_COOKIE_HTTPONLY=True,
    CSRF_COOKIE_SAMESITE="None",
)
class PrivilegeEscalationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient(enforce_csrf_checks=True)
        self.rol_investigador = Rol.objects.create(nombre="INVESTIGADOR")
        self.rol_admin = Rol.objects.create(nombre="ADMINISTRADOR")
        self.investigador = Usuario.objects.create_user(
            username="investigador-no-admin",
            email="no-admin@example.test",
            password=CLAVE,
            nombres="No",
            apellidos="Admin",
            fk_rol=self.rol_investigador,
        )
        self.admin = Usuario.objects.create_superuser(
            username="admin-autorizado",
            email="admin@example.test",
            password=CLAVE,
            nombres="Admin",
            apellidos="Autorizado",
        )

    def _csrf(self):
        respuesta = self.client.get(
            f"{API_AUTH}csrf/", HTTP_ORIGIN=FRONTEND, secure=True
        )
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.data["results"]["csrfToken"]

    def _registro(self, datos):
        return self.client.post(
            f"{API_AUTH}registro/",
            datos,
            format="json",
            HTTP_ORIGIN=FRONTEND,
            HTTP_X_CSRFTOKEN=self._csrf(),
            secure=True,
        )

    def _jwt(self, usuario, *, rol_declarado=None):
        token = RefreshToken.for_user(usuario).access_token
        if rol_declarado:
            # Simula una claim maliciosa en un token local firmado.
            # El backend debe consultar el rol en BD, no confiar en claims.
            token["rol"] = rol_declarado
            token["is_staff"] = True
            token["is_superuser"] = True
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_registro_valido_crea_solo_investigador_sin_flags_privilegiados(self):
        respuesta = self._registro({
            "nombre_completo": "Investigador Nuevo",
            "email": "nuevo@example.test",
            "password": CLAVE,
        })
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        nuevo = Usuario.objects.get(email="nuevo@example.test")
        self.assertEqual(nuevo.fk_rol.nombre, "INVESTIGADOR")
        self.assertFalse(nuevo.is_staff)
        self.assertFalse(nuevo.is_superuser)
        self.assertEqual(respuesta.data["results"]["user"]["rol"], "INVESTIGADOR")

    def test_registro_rechaza_cualquier_campo_para_autoproclamarse_admin(self):
        campos_hostiles = (
            {"rol": "ADMINISTRADOR"},
            {"fk_rol": self.rol_admin.pk},
            {"fk_rol_id": self.rol_admin.pk},
            {"is_staff": True},
            {"is_superuser": True},
            {"activo": True},
            {"id_usuario": self.admin.pk},
            {"user_permissions": ["auth.add_user"]},
            {"user": {"rol": "ADMINISTRADOR"}},
        )
        for indice, extra in enumerate(campos_hostiles):
            with self.subTest(extra=extra):
                correo = f"intento-{indice}@example.test"
                respuesta = self._registro({
                    "nombre_completo": "Prueba de Privilegios",
                    "email": correo,
                    "password": CLAVE,
                    **extra,
                })
                self.assertEqual(respuesta.status_code, 400, respuesta.content)
                self.assertFalse(Usuario.objects.filter(email=correo).exists())

    def test_login_rechaza_campos_de_rol_manipulados(self):
        respuesta = self.client.post(
            f"{API_AUTH}token/",
            {
                "email": self.investigador.email,
                "password": CLAVE,
                "rol": "ADMINISTRADOR",
                "is_superuser": True,
            },
            format="json",
            HTTP_ORIGIN=FRONTEND,
            HTTP_X_CSRFTOKEN=self._csrf(),
            secure=True,
        )
        self.assertEqual(respuesta.status_code, 401)
        self.assertNotIn("access", respuesta.data.get("results") or {})
        self.investigador.refresh_from_db()
        self.assertEqual(self.investigador.fk_rol.nombre, "INVESTIGADOR")

    def test_investigador_no_puede_crear_admin_por_endpoint_admin(self):
        self._jwt(self.investigador)
        respuesta = self.client.post(
            "/api/v1/admin/usuarios/",
            {
                "username": "intruso-admin",
                "nombre_completo": "Intruso Privilegios",
                "email": "intruso@example.test",
                "password": CLAVE,
                "rol": "ADMINISTRADOR",
                "activo": True,
            },
            format="json",
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(Usuario.objects.filter(username="intruso-admin").exists())

    def test_investigador_no_puede_cambiar_su_rol_ni_otro_usuario(self):
        self._jwt(self.investigador)
        payload = {
            "nombre_completo": "Usuario Alterado",
            "rol": "ADMINISTRADOR",
            "activo": True,
        }
        for id_usuario in (self.investigador.pk, self.admin.pk):
            with self.subTest(id_usuario=id_usuario):
                respuesta = self.client.patch(
                    f"/api/v1/admin/usuarios/{id_usuario}/",
                    payload,
                    format="json",
                )
                self.assertEqual(respuesta.status_code, 403)
        self.investigador.refresh_from_db()
        self.assertEqual(self.investigador.fk_rol.nombre, "INVESTIGADOR")
        self.assertFalse(self.investigador.is_staff)
        self.assertFalse(self.investigador.is_superuser)
        self.assertEqual(self.client.patch(f"{API_AUTH}perfil/", payload, format="json").status_code, 405)

    def test_afirmar_rol_admin_en_claim_jwt_no_otorga_permisos(self):
        self._jwt(self.investigador, rol_declarado="ADMINISTRADOR")
        for ruta in (
            "/api/v1/admin/usuarios/",
            "/api/v1/admin/datasets/",
            "/api/v1/admin/datasets-analisis/",
            "/api/v1/admin/entrenamientos/",
            "/api/v1/admin/modelos/",
        ):
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(ruta)
                self.assertEqual(respuesta.status_code, 403)
        perfil = self.client.get(f"{API_AUTH}perfil/")
        self.assertEqual(perfil.status_code, 200)
        self.assertEqual(perfil.data["results"]["rol"], "INVESTIGADOR")

    def test_admin_autorizado_crea_administrador_solo_en_endpoint_protegido(self):
        self._jwt(self.admin)
        respuesta = self.client.post(
            "/api/v1/admin/usuarios/",
            {
                "username": "admin-creado-por-admin",
                "nombre_completo": "Administrador Dos",
                "email": "admin-dos@example.test",
                "password": CLAVE,
                "rol": "ADMINISTRADOR",
                "activo": True,
            },
            format="json",
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        creado = Usuario.objects.get(username="admin-creado-por-admin")
        self.assertEqual(creado.fk_rol.nombre, "ADMINISTRADOR")
        # Rol de negocio ADMINISTRADOR no equivale a superusuario Django.
        self.assertFalse(creado.is_staff)
        self.assertFalse(creado.is_superuser)

    def test_admin_no_puede_enviar_flags_ocultos_en_creacion_ni_edicion(self):
        self._jwt(self.admin)
        crear = {
            "username": "elevado",
            "nombre_completo": "Elevación No Permitida",
            "email": "elevado@example.test",
            "password": CLAVE,
            "rol": "ADMINISTRADOR",
            "activo": True,
            "is_superuser": True,
        }
        respuesta = self.client.post("/api/v1/admin/usuarios/", crear, format="json")
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Usuario.objects.filter(username="elevado").exists())
        editar = self.client.patch(
            f"/api/v1/admin/usuarios/{self.investigador.pk}/",
            {
                "nombre_completo": "No Admin",
                "rol": "INVESTIGADOR",
                "activo": True,
                "is_superuser": True,
            },
            format="json",
        )
        self.assertEqual(editar.status_code, 400)
        self.investigador.refresh_from_db()
        self.assertFalse(self.investigador.is_superuser)
