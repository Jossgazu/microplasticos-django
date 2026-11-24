"""Pruebas de contrato, seguridad y ciclo de vida de media derivada privada."""

import io
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Analisis, Dataset, Muestra, Usuario
from .services.media_derivados import TAMANOS, fuente, generar_derivados, obtener_derivado


class MediaDerivadaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = Usuario.objects.create_user("owner-der", "owner-der@example.com", "Pass123!")
        cls.otro = Usuario.objects.create_user("otro-der", "otro-der@example.com", "Pass123!")
        cls.admin = Usuario.objects.create_superuser("admin-der", "admin-der@example.com", "Pass123!")
        cls.muestra = Muestra.objects.create(
            fk_usuario=cls.owner, codigo="DER", punto_monitoreo="Laboratorio",
            fecha_colecta=date(2026, 11, 24),
        )

    def setUp(self):
        cache.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        configuracion = override_settings(MEDIA_ROOT=tmp.name)
        configuracion.enable()
        self.addCleanup(configuracion.disable)
        self.raiz = Path(tmp.name)
        self.analisis = Analisis.objects.create(
            fk_muestra=self.muestra, fk_usuario=self.owner, modelo_version="v1",
            canal_led="BLANCO", estado="COMPLETADO",
            ruta_imagen_original="analisis/originales/prueba.png",
            ruta_imagen_segmentada="analisis/segmentadas/prueba.jpg",
        )
        self.originales = {}
        for tipo in ("original", "anotada"):
            archivo = getattr(self.analisis, "ruta_imagen_original" if tipo == "original" else "ruta_imagen_segmentada")
            ruta = Path(archivo.path)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            with Image.new("RGB", (2400, 1200), "blue") as imagen:
                imagen.paste("red", (0, 0, 1200, 600))
                imagen.save(ruta)
            self.originales[tipo] = ruta.read_bytes()

    def url(self, tipo="original", variante="thumb"):
        return reverse("analisis-private-media-derivado", args=[self.analisis.pk, tipo, variante])

    def login(self, usuario):
        self.client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + str(RefreshToken.for_user(usuario).access_token)

    def generar(self, tipo):
        _, huella = fuente(self.analisis, tipo)
        self.assertTrue(generar_derivados(self.analisis.pk, tipo, huella))
        return huella

    @patch("apps.api.tasks.generar_media_derivada.apply_async")
    def test_faltante_programa_una_vez_sin_decodificar(self, enqueue):
        self.login(self.owner)
        with patch("apps.api.services.media_derivados.Image.open") as abrir:
            for variante in TAMANOS:
                respuesta = self.client.get(self.url(variante=variante), HTTP_ACCEPT="image/webp")
                self.assertEqual(respuesta.status_code, 202)
                self.assertIn("no-store", respuesta["Cache-Control"])
                self.assertEqual(respuesta["Retry-After"], "3")
            abrir.assert_not_called()
        enqueue.assert_called_once()

    @patch("apps.api.tasks.generar_media_derivada.apply_async")
    def test_anonimo_ajeno_y_rutas_invalidas_no_programan(self, enqueue):
        self.assertEqual(self.client.get(self.url()).status_code, 401)
        self.login(self.otro)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.login(self.owner)
        self.assertEqual(self.client.get(self.url(tipo="otro")).status_code, 404)
        self.assertEqual(self.client.get(self.url(variante="otro")).status_code, 404)
        self.analisis.ruta_imagen_original.name = "analisis/originales/../../otra.png"
        self.analisis.save(update_fields=["ruta_imagen_original"])
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        enqueue.assert_not_called()

    def test_variantes_dimensiones_orientacion_idempotencia_y_privacidad(self):
        self.login(self.owner)
        for tipo in ("original", "anotada"):
            huella = self.generar(tipo)
            ruta, _ = fuente(self.analisis, tipo)
            self.assertEqual(ruta.read_bytes(), self.originales[tipo])
            for variante, limite in TAMANOS.items():
                with self.subTest(tipo=tipo, variante=variante):
                    respuesta = self.client.get(self.url(tipo, variante), HTTP_ACCEPT="image/webp",
                                                 HTTP_ORIGIN="https://microplastscan.online")
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertEqual(respuesta["Content-Type"], "image/webp")
                    self.assertEqual(respuesta["X-Image-Width"], "2400")
                    self.assertEqual(respuesta["X-Image-Height"], "1200")
                    self.assertIn("X-Image-Width", respuesta["Access-Control-Expose-Headers"])
                    self.assertIn("no-store", respuesta["Cache-Control"])
                    with Image.open(io.BytesIO(b"".join(respuesta.streaming_content))) as img:
                        self.assertEqual(img.format, "WEBP")
                        self.assertEqual(img.size, (limite, limite // 2))
                        r, g, b = img.getpixel((10, 10))
                        self.assertGreater(r, b)
                        r, g, b = img.getpixel((limite - 10, limite // 2 - 10))
                        self.assertGreater(b, r)
                    ruta_der, nombre, _, _ = obtener_derivado(self.analisis.pk, tipo, huella, variante)
                    self.assertEqual(self.client.get("/media/" + nombre).status_code, 404)
                    antes = ruta_der.stat().st_mtime_ns
                    self.assertTrue(generar_derivados(self.analisis.pk, tipo, huella))
                    self.assertEqual(ruta_der.stat().st_mtime_ns, antes)
        self.login(self.otro)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.login(self.admin)
        # El proxy de producción activa X-Accel en todas las peticiones.
        # Los derivados deben evitarlo para preservar MIME y dimensiones.
        for tipo in ("original", "anotada"):
            for variante, limite in TAMANOS.items():
                with self.subTest(tipo=tipo, variante=variante):
                    respuesta = self.client.get(self.url(tipo, variante), HTTP_X_PRIVATE_MEDIA_ACCEL="1")
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertNotIn("X-Accel-Redirect", respuesta)
                    self.assertEqual(respuesta["Content-Type"], "image/webp")
                    self.assertEqual(respuesta["X-Image-Width"], "2400")
                    self.assertEqual(respuesta["X-Image-Height"], "1200")
                    self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")
                    self.assertIn("no-store", respuesta["Cache-Control"])
                    contenido = b"".join(respuesta.streaming_content)
                    self.assertEqual(int(respuesta["Content-Length"]), len(contenido))
                    self.assertEqual(contenido[:4], b"RIFF")
                    self.assertEqual(contenido[8:12], b"WEBP")
                    with Image.open(io.BytesIO(contenido)) as img:
                        self.assertEqual(img.size, (limite, limite // 2))
        original = self.client.get(reverse("analisis-private-media", args=[self.analisis.pk, "original"]),
                                   HTTP_X_PRIVATE_MEDIA_ACCEL="1")
        self.assertEqual(original.status_code, 200)
        self.assertIn("X-Accel-Redirect", original)

    def test_no_amplia_y_reemplazo_fuente_invalida_derivados(self):
        ruta, _ = fuente(self.analisis, "original")
        anterior = self.generar("original")
        with Image.new("RGB", (100, 200), "blue") as imagen:
            imagen.save(ruta)
        _, actual = fuente(self.analisis, "original")
        self.assertNotEqual(anterior, actual)
        self.assertIsNone(obtener_derivado(self.analisis.pk, "original", actual, "thumb"))
        self.assertFalse(generar_derivados(self.analisis.pk, "original", anterior))
        self.generar("original")
        ruta_der, _, ancho, alto = obtener_derivado(self.analisis.pk, "original", actual, "preview")
        self.assertEqual((ancho, alto), (100, 200))
        with Image.open(ruta_der) as imagen:
            self.assertEqual(imagen.size, (100, 200))
        self.assertIsNone(obtener_derivado(self.analisis.pk, "original", anterior, "thumb"))

    def test_eliminacion_tras_commit_y_tarea_tardia(self):
        huella = self.generar("original")
        self.generar("anotada")
        pk = self.analisis.pk
        carpeta = self.raiz / "analisis/derivados" / str(pk)
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                Analisis.objects.filter(pk=pk).delete()
                self.assertTrue(carpeta.is_dir())
        self.assertFalse(carpeta.exists())
        self.assertFalse(generar_derivados(pk, "original", huella))
        self.assertFalse(carpeta.exists())

    def test_rollback_conserva_derivados(self):
        huella = self.generar("original")
        pk = self.analisis.pk
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    Analisis.objects.filter(pk=pk).delete()
                    raise ValueError("rollback")
            except ValueError:
                pass
        self.assertIsNotNone(obtener_derivado(pk, "original", huella, "thumb"))

    def test_preparar_lote_historico_dry_run_y_generacion_idempotente(self):
        lote = Dataset.objects.create(fk_usuario=self.owner, fk_muestra=self.muestra, nombre="Derivados", version="v1")
        self.analisis.fk_dataset = lote
        self.analisis.save(update_fields=["fk_dataset"])
        salida = io.StringIO()
        call_command("preparar_media_derivada", dataset_id=lote.pk, dry_run=True, stdout=salida)
        self.assertIn("pendientes=2", salida.getvalue())
        self.assertFalse((self.raiz / "analisis/derivados").exists())
        salida = io.StringIO()
        call_command("preparar_media_derivada", dataset_id=lote.pk, stdout=salida)
        self.assertIn("generadas=2", salida.getvalue())
        salida = io.StringIO()
        call_command("preparar_media_derivada", dataset_id=lote.pk, stdout=salida)
        self.assertIn("existentes=2", salida.getvalue())
        self.assertIn("generadas=0", salida.getvalue())
