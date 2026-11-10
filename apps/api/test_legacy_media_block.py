"""Regresion: no reaparecen las antiguas URLs publicas de archivos."""

from django.test import TestCase


class LegacyMediaBlockTests(TestCase):
    def test_rutas_antiguas_nunca_se_entregan(self):
        for path in (
            "/media",
            "/media/",
            "/media/analisis/originales/LL_C13.png",
            "/media/datasets/archivos/dataset.zip",
            "/media/modelos/entrenados/best.pt",
            "/MEDIA/analisis/originales/archivo.png",
            "/media%2Fanalisis%2Foriginales%2Farchivo.png",
        ):
            with self.subTest(path=path):
                for method in ("get", "head", "options"):
                    response = getattr(self.client, method)(path)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")

    def test_ruta_privada_y_healthcheck_siguen_enrutando(self):
        self.assertEqual(self.client.get("/healthz/").status_code, 200)
        self.assertEqual(
            self.client.get("/api/v1/private-media/analisis/999/original/").status_code,
            401,
        )
