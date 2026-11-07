"""Regresión de acceso JWT a imágenes originales y anotadas, sin Nginx."""

import tempfile
from datetime import date
from pathlib import Path
from uuid import UUID

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Analisis, Dataset, Entrenamiento, Muestra, Rol, Usuario
from .serializers import AnalisisSerializer, DatasetSerializer, EntrenamientoSerializer
from .services.datasets_analisis import imagenes_dataset, muestras_con_totales, resumen_dataset


class PrivateMediaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        investigador = Rol.objects.create(nombre="INVESTIGADOR")
        admin = Rol.objects.create(nombre="ADMINISTRADOR")
        cls.propietario = Usuario.objects.create_user(
            username="media-owner", email="media-owner@example.com", password="Pass123!",
            nombres="Prueba", apellidos="Owner", fk_rol=investigador,
        )
        cls.ajeno = Usuario.objects.create_user(
            username="media-foreign", email="media-foreign@example.com", password="Pass123!",
            nombres="Prueba", apellidos="Foreign", fk_rol=investigador,
        )
        cls.administrador = Usuario.objects.create_user(
            username="media-admin", email="media-admin@example.com", password="Pass123!",
            nombres="Prueba", apellidos="Admin", fk_rol=admin,
        )
        cls.muestra = Muestra.objects.create(
            fk_usuario=cls.propietario, codigo="MEDIA-JWT-01",
            punto_monitoreo="Laboratorio", fecha_colecta=date(2026, 11, 6),
        )

    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        contexto = override_settings(MEDIA_ROOT=self.media.name)
        contexto.enable()
        self.addCleanup(contexto.disable)
        self.analisis = Analisis.objects.create(
            fk_muestra=self.muestra, fk_usuario=self.propietario,
            modelo_version="v1", canal_led="BLANCO", estado="COMPLETADO",
            ruta_imagen_original="analisis/originales/analisis_76.png",
            ruta_imagen_segmentada="analisis/segmentadas/analisis_76_anotada.jpg",
        )
        self.original = b"imagen original historica"
        self.anotada = b"imagen anotada historica"
        for ruta, contenido in (
            (self.analisis.ruta_imagen_original.name, self.original),
            (self.analisis.ruta_imagen_segmentada.name, self.anotada),
        ):
            archivo = Path(self.media.name, ruta)
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_bytes(contenido)

    def _url(self, tipo="original"):
        return reverse("analisis-private-media", args=[self.analisis.pk, tipo])

    def _autenticar(self, usuario):
        access = str(RefreshToken.for_user(usuario).access_token)
        self.client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {access}"

    def test_anonimo_sin_token_401(self):
        respuesta = self.client.get(self._url())
        self.assertEqual(respuesta.status_code, 401)
        self.assertEqual(respuesta["WWW-Authenticate"], 'Bearer realm="api"')

    def test_accept_image_wildcard_no_bloquea_la_negociacion_ni_permisos(self):
        # Reproduce exactamente el 406 reportado desde ImagenProtegida.
        for accept in ("image/*", "image/png", "*/*"):
            with self.subTest(accept=accept):
                self._autenticar(self.propietario)
                respuesta = self.client.get(self._url(), HTTP_ACCEPT=accept)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta["Content-Type"], "image/png")
                self.assertEqual(b"".join(respuesta.streaming_content), self.original)
                self._autenticar(self.ajeno)
                prohibida = self.client.get(self._url(), HTTP_ACCEPT=accept)
                self.assertEqual(prohibida.status_code, 404)
                self.client.defaults.pop("HTTP_AUTHORIZATION", None)
                anonima = self.client.get(self._url(), HTTP_ACCEPT=accept)
                self.assertEqual(anonima.status_code, 401)

    def test_token_invalido_401(self):
        self.client.defaults["HTTP_AUTHORIZATION"] = "Bearer invalido"
        self.assertEqual(self.client.get(self._url()).status_code, 401)

    def test_usuario_ajeno_recibe_404_sin_revelar_archivo(self):
        self._autenticar(self.ajeno)
        for tipo in ("original", "anotada"):
            with self.subTest(tipo=tipo):
                self.assertEqual(self.client.get(self._url(tipo)).status_code, 404)

    def test_propietario_recupera_original_y_anotada_historicas(self):
        self._autenticar(self.propietario)
        for tipo, esperado, content_type in (
            ("original", self.original, "image/png"),
            ("anotada", self.anotada, "image/jpeg"),
        ):
            with self.subTest(tipo=tipo):
                respuesta = self.client.get(self._url(tipo))
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta["Content-Type"], content_type)
                self.assertEqual(b"".join(respuesta.streaming_content), esperado)
                self.assertIn("no-store", respuesta["Cache-Control"])
                self.assertNotIn("analisis_76", respuesta.get("Content-Disposition", ""))

    def test_administrador_accede_a_imagen_de_otro_usuario(self):
        self._autenticar(self.administrador)
        respuesta = self.client.get(self._url("anotada"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(b"".join(respuesta.streaming_content), self.anotada)

    def test_tipo_invalido_id_inexistente_y_traversal_se_rechazan(self):
        self._autenticar(self.propietario)
        self.assertEqual(self.client.get(self._url("otra")).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("analisis-private-media", args=[999999, "original"]))
            .status_code, 404,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/private-media/analisis/{self.analisis.pk}/../").status_code,
            404,
        )
        self.analisis.ruta_imagen_original.name = "analisis/originales/../../fuera.png"
        self.analisis.save(update_fields=["ruta_imagen_original"])
        self.assertEqual(self.client.get(self._url()).status_code, 404)

    def test_archivo_faltante_devuelve_404(self):
        self._autenticar(self.propietario)
        Path(self.media.name, self.analisis.ruta_imagen_original.name).unlink()
        self.assertEqual(self.client.get(self._url()).status_code, 404)

    def test_cabecera_nginx_habilita_redireccion_interna_sin_enviar_bytes(self):
        self._autenticar(self.propietario)
        respuesta = self.client.get(self._url(), HTTP_X_PRIVATE_MEDIA_ACCEL="1")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            respuesta["X-Accel-Redirect"], "/_private_media/analisis/originales/analisis_76.png"
        )
        self.assertEqual(respuesta.content, b"")

    def test_urls_serializadas_y_preview_no_exponen_rutas_de_disco(self):
        from rest_framework.test import APIRequestFactory

        peticion = APIRequestFactory().get("/api/v1/datasets-analisis/")
        serializer = AnalisisSerializer(self.analisis, context={"request": peticion})
        self.assertEqual(serializer.data["ruta_imagen_original"],
                         "http://testserver" + self._url("original"))
        self.assertEqual(serializer.data["ruta_imagen_segmentada"],
                         "http://testserver" + self._url("anotada"))

        muestra = muestras_con_totales(usuario=self.propietario).get(pk=self.muestra.pk)
        resumen = resumen_dataset(muestra, peticion)
        self.assertEqual(resumen["preview_url"], "http://testserver" + self._url("anotada"))
        self.assertEqual(
            resumen["imagen_reciente"]["ruta_imagen_original"],
            "http://testserver" + self._url("original"),
        )
        detalle = imagenes_dataset(muestra, peticion)
        self.assertEqual(detalle[0]["ruta_imagen_segmentada"],
                         "http://testserver" + self._url("anotada"))

    def test_archivos_nuevos_tienen_uuid_y_conservan_extension(self):
        original = Analisis.objects.create(
            fk_muestra=self.muestra, fk_usuario=self.propietario,
            modelo_version="v1", canal_led="AZUL", estado="EN_COLA",
        )
        original.ruta_imagen_original.save("Nombre-Facil-75.PNG", ContentFile(b"falso"), save=True)
        original.ruta_imagen_segmentada.save("analisis_75_anotada.jpg", ContentFile(b"jpeg"), save=True)
        ruta_original = Path(original.ruta_imagen_original.name)
        ruta_anotada = Path(original.ruta_imagen_segmentada.name)
        self.assertEqual(ruta_original.parent.as_posix(), "analisis/originales")
        self.assertEqual(ruta_anotada.parent.as_posix(), "analisis/segmentadas")
        self.assertEqual(ruta_original.suffix, ".png")
        self.assertEqual(ruta_anotada.suffix, ".jpg")
        self.assertEqual(len(UUID(ruta_original.stem).hex), 32)
        self.assertEqual(len(UUID(ruta_anotada.stem).hex), 32)
        self.assertNotEqual(ruta_original.stem, ruta_anotada.stem)

    def test_media_directo_ya_no_tiene_ruta_publica_django(self):
        # El proxy Nginx responde 403 y Django no tiene fallback: devuelve 404.
        self.assertEqual(self.client.get("/media/analisis/originales/analisis_76.png").status_code, 404)

    def _preparar_archivos_administrativos(self):
        dataset = Dataset.objects.create(
            fk_usuario=self.propietario, nombre="Dataset privado", version="v1",
            archivo="datasets/archivos/datos-protegidos.zip",
        )
        modelo = Entrenamiento.objects.create(
            fk_usuario=self.propietario, fk_dataset=dataset,
            version="modelo-privado-v1", estado="COMPLETADO", origen="IMPORTADO",
            ruta_modelo="modelos/entrenados/checkpoint-antiguo.pt",
        )
        for nombre, contenido in (
            (dataset.archivo.name, b"ZIP solo propietario"),
            (modelo.ruta_modelo.name, b"PESOS privados"),
        ):
            ruta = Path(self.media.name, nombre)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
        return dataset, modelo

    def test_descargas_zip_pt_requieren_jwt_y_propietario_o_admin(self):
        dataset, modelo = self._preparar_archivos_administrativos()
        casos = (
            (reverse("dataset-private-media", args=[dataset.pk]), b"ZIP solo propietario"),
            (reverse("entrenamiento-private-media", args=[modelo.pk]), b"PESOS privados"),
        )
        for url, _ in casos:
            self.assertEqual(self.client.get(url).status_code, 401)
        self._autenticar(self.ajeno)
        for url, _ in casos:
            self.assertEqual(self.client.get(url).status_code, 404)

        for usuario in (self.propietario, self.administrador):
            self._autenticar(usuario)
            for url, esperado in casos:
                with self.subTest(usuario=usuario.pk, url=url):
                    respuesta = self.client.get(url)
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertEqual(b"".join(respuesta.streaming_content), esperado)
                    self.assertTrue(respuesta["Content-Disposition"].startswith("attachment;"))
                    self.assertNotIn("datos-protegidos", respuesta["Content-Disposition"])
                    self.assertNotIn("checkpoint-antiguo", respuesta["Content-Disposition"])
        self.assertEqual(self.client.get("/media/datasets/archivos/datos-protegidos.zip").status_code, 404)
        self.assertEqual(self.client.get("/media/modelos/entrenados/checkpoint-antiguo.pt").status_code, 404)

    def test_urls_de_zip_y_pt_se_serializan_como_recursos_privados(self):
        from rest_framework.test import APIRequestFactory

        dataset, modelo = self._preparar_archivos_administrativos()
        peticion = APIRequestFactory().get("/api/v1/admin/datasets/")
        self.assertEqual(
            DatasetSerializer(dataset, context={"request": peticion}).data["archivo_url"],
            "http://testserver" + reverse("dataset-private-media", args=[dataset.pk]),
        )
        self.assertEqual(
            EntrenamientoSerializer(modelo, context={"request": peticion}).data["modelo_url"],
            "http://testserver" + reverse("entrenamiento-private-media", args=[modelo.pk]),
        )

    def test_descarga_admin_rechaza_archivo_ausente_y_ruta_corrupta(self):
        dataset, modelo = self._preparar_archivos_administrativos()
        self._autenticar(self.administrador)
        Path(self.media.name, dataset.archivo.name).unlink()
        self.assertEqual(
            self.client.get(reverse("dataset-private-media", args=[dataset.pk])).status_code,
            404,
        )
        modelo.ruta_modelo.name = "modelos/entrenados/../../../peligroso.pt"
        modelo.save(update_fields=["ruta_modelo"])
        self.assertEqual(
            self.client.get(
                reverse("entrenamiento-private-media", args=[modelo.pk])
            ).status_code, 404,
        )
