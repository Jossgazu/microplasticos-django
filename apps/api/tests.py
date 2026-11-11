import io
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from .models import Analisis, Muestra, Particula, Rol, Usuario


def imagen_prueba(nombre="muestra.png"):
    contenido = io.BytesIO()
    Image.new("RGB", (32, 24), color=(30, 80, 160)).save(contenido, format="PNG")
    return SimpleUploadedFile(nombre, contenido.getvalue(), content_type="image/png")


class APIBaseTestCase(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.rol, _ = Rol.objects.get_or_create(nombre="INVESTIGADOR")
        self.usuario = Usuario.objects.create_user(
            username="investigador",
            email="investigador@example.com",
            password="ClaveSegura2026!",
            nombres="Josse",
            apellidos="Gallegos",
            fk_rol=self.rol,
        )
        self.muestra = Muestra.objects.create(
            fk_usuario=self.usuario,
            codigo="MOQ-2026-001",
            punto_monitoreo="Carumas",
            fecha_colecta=date(2026, 10, 31),
        )

    def autenticar(self):
        respuesta = self.client.post(
            "/api/v1/auth/token/",
            {"email": self.usuario.email, "password": "ClaveSegura2026!"},
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK, respuesta.data)
        token = respuesta.data["results"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return respuesta.data["results"]


class UsuarioManagerTests(APITestCase):
    def test_create_user_acepta_el_id_del_rol(self):
        rol = Rol.objects.create(nombre="INVESTIGADOR")
        usuario = Usuario.objects.create_user(
            username="investigador-id",
            email="investigador-id@example.com",
            password="ClaveSegura2026!",
            nombres="Investigador",
            apellidos="ID",
            fk_rol=rol.pk,
        )
        self.assertEqual(usuario.fk_rol, rol)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)

    def test_create_superuser_asigna_administrador_y_permisos(self):
        usuario = Usuario.objects.create_superuser(
            username="root",
            email="root@example.com",
            password="ClaveSegura2026!",
            nombres="Root",
            apellidos="Admin",
        )
        self.assertEqual(usuario.fk_rol.nombre, "ADMINISTRADOR")
        self.assertTrue(usuario.activo)
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.is_superuser)
        self.assertTrue(usuario.has_perm("auth.add_user"))
        self.assertNotIn("fk_rol", Usuario.REQUIRED_FIELDS)

    def test_comando_createsuperuser_no_requiere_rol(self):
        from django.core.management import call_command

        with patch.dict(
            "os.environ",
            {"DJANGO_SUPERUSER_PASSWORD": "ClaveSegura2026!"},
        ):
            call_command(
                "createsuperuser",
                interactive=False,
                username="root-comando",
                email="root-comando@example.com",
                nombres="Root",
                apellidos="Comando",
                verbosity=0,
            )
        usuario = Usuario.objects.get(username="root-comando")
        self.assertEqual(usuario.fk_rol.nombre, "ADMINISTRADOR")
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.is_superuser)


class AdministradorDjangoTests(APITestCase):
    def test_superusuario_puede_ver_todas_las_tablas(self):
        from .models import Dataset, Entrenamiento, Imagen

        usuario = Usuario.objects.create_superuser(
            username="admin-tablas",
            email="admin-tablas@example.com",
            password="ClaveSegura2026!",
            nombres="Admin",
            apellidos="Tablas",
        )
        self.client.force_login(usuario)
        self.assertEqual(self.client.get("/admin/").status_code, status.HTTP_200_OK)

        modelos = (
            Rol,
            Usuario,
            Dataset,
            Entrenamiento,
            Imagen,
            Muestra,
            Analisis,
            Particula,
        )
        for modelo in modelos:
            with self.subTest(modelo=modelo.__name__):
                respuesta = self.client.get(
                    f"/admin/api/{modelo._meta.model_name}/"
                )
                self.assertEqual(respuesta.status_code, status.HTTP_200_OK)


class AutenticacionTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        # ScopedRateThrottle usa el caché global: una ejecución previa de otras
        # suites no debe agotar el límite de estas pruebas funcionales locales.
        from django.core.cache import cache

        cache.clear()

    def test_registro_devuelve_usuario_y_tokens(self):
        from django.conf import settings

        respuesta = self.client.post(
            "/api/v1/auth/registro/",
            {
                "nombre_completo": "Rodrigo Ayaque",
                "email": "rodrigo@example.com",
                "password": "OtraClave2026!",
            },
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED)
        resultado = respuesta.data["results"]
        self.assertIn("access", resultado)
        self.assertNotIn("refresh", resultado)
        self.assertIn(settings.AUTH_REFRESH_COOKIE_NAME, respuesta.cookies)
        self.assertTrue(respuesta.cookies[settings.AUTH_REFRESH_COOKIE_NAME]["httponly"])
        self.assertEqual(resultado["user"]["rol"], "INVESTIGADOR")
        self.assertEqual(resultado["user"]["nombre_completo"], "Rodrigo Ayaque")

    def test_inicia_sesion_con_correo_o_username(self):
        for identificador in (self.usuario.email, self.usuario.username):
            with self.subTest(identificador=identificador):
                respuesta = self.client.post(
                    "/api/v1/auth/token/",
                    {
                        "email" if "@" in identificador else "username": identificador,
                        "password": "ClaveSegura2026!",
                    },
                    format="json",
                )
                self.assertEqual(respuesta.status_code, status.HTTP_200_OK, respuesta.data)
                self.assertEqual(
                    respuesta.data["results"]["user"]["email"], self.usuario.email
                )

    def test_perfil_requiere_jwt(self):
        self.assertEqual(
            self.client.get("/api/v1/auth/perfil/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.autenticar()
        respuesta = self.client.get("/api/v1/auth/perfil/")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(
            respuesta.data["results"]["email"], "investigador@example.com"
        )

    def test_refresh_rota_y_logout_invalida_el_refresh(self):
        from django.conf import settings

        self.autenticar()
        cookie = settings.AUTH_REFRESH_COOKIE_NAME
        token_original = self.client.cookies[cookie].value
        respuesta = self.client.post(
            "/api/v1/auth/token/refresh/",
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertIn("access", respuesta.data["results"])
        self.assertNotIn("refresh", respuesta.data["results"])
        refresh_nuevo = self.client.cookies[cookie].value
        self.assertNotEqual(refresh_nuevo, token_original)
        self.assertTrue(self.client.cookies[cookie]["httponly"])

        respuesta = self.client.post(
            "/api/v1/auth/cerrar-sesion/",
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.cookies[cookie].value, "")
        respuesta = self.client.post(
            "/api/v1/auth/token/refresh/",
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_refresh_y_logout_exigen_csrf_al_usar_cookies(self):
        from rest_framework.test import APIClient

        cliente = APIClient(enforce_csrf_checks=True)
        csrf = cliente.get("/api/v1/auth/csrf/")
        self.assertEqual(csrf.status_code, status.HTTP_200_OK)
        csrf_token = csrf.data["results"]["csrfToken"]

        sin_csrf = cliente.post(
            "/api/v1/auth/token/",
            {"email": self.usuario.email, "password": "ClaveSegura2026!"},
            format="json",
        )
        self.assertEqual(sin_csrf.status_code, status.HTTP_403_FORBIDDEN)
        autenticacion = cliente.post(
            "/api/v1/auth/token/",
            {"email": self.usuario.email, "password": "ClaveSegura2026!"},
            format="json", HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(autenticacion.status_code, status.HTTP_200_OK)
        self.assertEqual(cliente.post("/api/v1/auth/token/refresh/").status_code, 403)
        self.assertEqual(
            cliente.post("/api/v1/auth/token/refresh/", HTTP_X_CSRFTOKEN=csrf_token)
            .status_code, 200,
        )
        self.assertEqual(cliente.post("/api/v1/auth/cerrar-sesion/").status_code, 403)
        self.assertEqual(
            cliente.post("/api/v1/auth/cerrar-sesion/", HTTP_X_CSRFTOKEN=csrf_token)
            .status_code, 200,
        )


class MuestraTests(APIBaseTestCase):
    def test_usuario_crea_y_lista_solo_sus_muestras(self):
        otro = Usuario.objects.create_user(
            username="otro",
            email="otro@example.com",
            password="ClaveSegura2026!",
            nombres="Otro",
            apellidos="Usuario",
            fk_rol=self.rol,
        )
        Muestra.objects.create(
            fk_usuario=otro,
            codigo="PRIVADA-001",
            punto_monitoreo="Calacoa",
            fecha_colecta=date(2026, 10, 30),
        )
        self.autenticar()
        respuesta = self.client.post(
            "/api/v1/muestras/",
            {
                "codigo": "MOQ-2026-002",
                "punto_monitoreo": "San Cristóbal",
                "fecha_colecta": "2026-10-31",
            },
            format="json",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED)

        respuesta = self.client.get("/api/v1/muestras/")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(respuesta.data["count"], 2)
        codigos = {item["codigo"] for item in respuesta.data["results"]}
        self.assertEqual(codigos, {"MOQ-2026-001", "MOQ-2026-002"})


class MediaTests(APIBaseTestCase):
    def test_media_publica_bloqueada_y_archivo_historico_solo_con_jwt(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        contenido = b"\xff\xd8contenido-jpeg\xff\xd9"
        with tempfile.TemporaryDirectory() as directorio:
            ruta_relativa = "analisis/originales/analisis_76.jpg"
            ruta = Path(directorio) / ruta_relativa
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
            analisis = Analisis.objects.create(
                fk_muestra=self.muestra, fk_usuario=self.usuario,
                modelo_version="v1", canal_led="BLANCO", estado="COMPLETADO",
                ruta_imagen_original=ruta_relativa,
            )
            with override_settings(DEBUG=False, MEDIA_ROOT=directorio):
                self.assertEqual(self.client.get(f"/media/{ruta_relativa}").status_code, 404)
                token = str(RefreshToken.for_user(self.usuario).access_token)
                self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
                respuesta = self.client.get(
                    f"/api/v1/private-media/analisis/{analisis.pk}/original/"
                )
                self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
                self.assertEqual(respuesta["Content-Type"], "image/jpeg")
                self.assertEqual(
                    b"".join(respuesta.streaming_content),
                    contenido,
                )


class AnalisisTests(APIBaseTestCase):
    @patch("apps.api.services.analisis.servicio_yolo.analizar")
    def test_crea_analisis_y_persiste_detecciones(self, analizar):
        analizar.return_value = {
            "detecciones": [
                {
                    "area_um2": 120.5,
                    "perimetro_um": 44.2,
                    "circularidad": 0.75,
                    "convexidad": 1.0,
                    "confianza": 0.91,
                    "color": "AZUL",
                    "clase": "fibra",
                    "bbox_xyxy": [10, 20, 50, 70],
                    "segmentacion_xy": [[10, 20], [50, 20], [50, 70], [10, 70]],
                    "color_rgb": [12, 45, 205],
                    "fuente_color": "MASCARA",
                    "escala_um_por_pixel": 1.25,
                }
            ],
            "imagen_anotada": imagen_prueba().read(),
            "modelo_version": "yolo11m-microplasticos-v1",
        }
        self.autenticar()
        with tempfile.TemporaryDirectory() as directorio:
            with override_settings(MEDIA_ROOT=directorio):
                respuesta = self.client.post(
                    "/api/v1/analisis/",
                    {
                        "muestra_id": self.muestra.pk,
                        "canal_led": "BLANCO",
                        "imagen": imagen_prueba(),
                    },
                    format="multipart",
                )
                self.assertEqual(respuesta.status_code, status.HTTP_201_CREATED)
                analisis = Analisis.objects.get()
                self.assertEqual(analisis.estado, "COMPLETADO")
                self.assertEqual(analisis.particulas.count(), 1)
                particula = analisis.particulas.get()
                self.assertEqual(particula.clase_n1, "NO_DETERMINADO")
                self.assertIsNone(particula.confianza_n1)
                self.assertIsNone(particula.confianza_n3)
                self.assertEqual(particula.bbox_xyxy, [10, 20, 50, 70])
                self.assertEqual(particula.segmentacion_xy, [[10, 20], [50, 20], [50, 70], [10, 70]])
                self.assertEqual(particula.color_rgb, [12, 45, 205])
                self.assertEqual(particula.fuente_color, "MASCARA")
                self.assertEqual(str(particula.escala_um_por_pixel), "1.250000")
                detalle = self.client.get(f"/api/v1/analisis/{analisis.pk}/")
                self.assertEqual(detalle.status_code, status.HTTP_200_OK)
                self.assertEqual(detalle.data["results"]["particulas"][0]["color_rgb"], [12, 45, 205])
                self.assertEqual(detalle.data["results"]["particulas"][0]["fuente_color"], "MASCARA")
                self.assertEqual(particula.clase_n4, "FIBRA")
                self.assertIsNone(particula.clase_n2)
                self.assertTrue(analisis.ruta_imagen_segmentada)
                self.assertEqual(respuesta.data["results"]["total_particulas"], 1)
                self.assertEqual(respuesta.data["results"]["resumen"]["fibra"], 1)

    def test_no_permite_analizar_muestra_de_otro_usuario(self):
        otro = Usuario.objects.create_user(
            username="otro",
            email="otro@example.com",
            password="ClaveSegura2026!",
            nombres="Otro",
            apellidos="Usuario",
            fk_rol=self.rol,
        )
        privada = Muestra.objects.create(
            fk_usuario=otro,
            codigo="PRIVADA-001",
            punto_monitoreo="Calacoa",
            fecha_colecta=date(2026, 10, 30),
        )
        self.autenticar()
        respuesta = self.client.post(
            "/api/v1/analisis/",
            {"muestra": privada.pk, "imagen": imagen_prueba()},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Analisis.objects.count(), 0)

    def test_rechaza_archivo_que_no_es_imagen(self):
        self.autenticar()
        archivo = SimpleUploadedFile("falso.png", b"no es una imagen", "image/png")
        respuesta = self.client.post(
            "/api/v1/analisis/",
            {"muestra": self.muestra.pk, "imagen": archivo},
            format="multipart",
        )
        self.assertEqual(respuesta.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reporte_consolida_distribuciones(self):
        self.autenticar()
        analisis = Analisis.objects.create(
            fk_muestra=self.muestra,
            fk_usuario=self.usuario,
            modelo_version="v1",
            canal_led="BLANCO",
            ruta_imagen_original="analisis/originales/prueba.png",
            estado="COMPLETADO",
        )
        Particula.objects.create(
            fk_analisis=analisis,
            area_um2=100,
            perimetro_um=40,
            circularidad=0.8,
            convexidad=1,
            clase_n1="PLASTICO",
            confianza_n1=0.9,
            clase_n3="AZUL",
            confianza_n3=1,
            clase_n4="FIBRA",
            confianza_n4=0.9,
        )
        respuesta = self.client.get(f"/api/v1/analisis/{analisis.pk}/reporte/")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        self.assertEqual(
            respuesta.data["results"]["resumen"]["total_particulas"], 1
        )
        self.assertEqual(
            respuesta.data["results"]["distribucion"]["n4"],
            [{"clase": "FIBRA", "total": 1}],
        )


class DocumentacionTests(APITestCase):
    def test_openapi_y_swagger_son_publicos(self):
        respuesta = self.client.get("/api/schema/", HTTP_ACCEPT="application/json")
        self.assertEqual(respuesta.status_code, status.HTTP_200_OK)
        esquema = respuesta.json()
        self.assertIn("/api/v1/analisis/", esquema["paths"])
        self.assertIn("/api/v1/auth/registro/", esquema["paths"])
        self.assertIn("bearerAuth", esquema["components"]["securitySchemes"])
        self.assertEqual(
            self.client.get("/api/docs/swagger/").status_code, status.HTTP_200_OK
        )
