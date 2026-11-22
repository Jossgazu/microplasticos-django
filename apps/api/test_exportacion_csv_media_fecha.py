"""Un CSV de laboratorio: nombre fechado, trazabilidad MEDIA y compatibilidad."""

import csv
import io
from datetime import datetime, timezone
from unittest.mock import patch

from .models import Analisis, Dataset, MediaImagen, Particula
from .services.reportes_pdf import contexto_informe, html_informe
from .tests import APIBaseTestCase


class ExportacionCsvMediaFechaTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        self.autenticar()
        self.dataset = Dataset.objects.create(
            fk_usuario=self.usuario, fk_muestra=self.muestra,
            nombre="Lote micrografías", version="lote-qa-fechas-1",
        )
        self.analisis = Analisis.objects.create(
            fk_muestra=self.muestra, fk_dataset=self.dataset,
            fk_usuario=self.usuario, modelo_version="test",
            canal_led="BLANCO", estado="COMPLETADO",
            ruta_imagen_original="analisis/originales/f23487f0-uuid.png",
            # Nombre antiguo deliberadamente distinto: MEDIA debe prevalecer.
            nombre_archivo_original="LC C1.png",
        )

    def _exportar(self):
        with patch("apps.api.views.timezone.now", return_value=datetime(
            2026, 11, 22, 2, 10, tzinfo=timezone.utc,
        )):
            return self.client.get("/api/v1/resultados/exportar/", {
                "analisis_ids": str(self.analisis.pk),
            })

    def test_cabecera_y_nombre_csv_con_fecha_colecta_y_fecha_lima(self):
        respuesta = self._exportar()
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Disposition"],
            f'attachment; filename="microplastscan_moq-2026-001_lote-{self.dataset.pk}'
            '_colecta-2026-10-31_exportado-2026-11-21.csv"')
        # Incluso sin partículas el nombre corresponde al lote y conserva
        # el contrato estricto de diez columnas y dos cabeceras de laboratorio.
        contenido = b"".join(respuesta.streaming_content)
        self.assertTrue(contenido.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(contenido.count(b"\xef\xbb\xbf"), 1)
        filas = list(csv.reader(io.StringIO(contenido.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(filas, [
            ["Posición", "", "Conteo", "Morfologia", "", "", "", "", "", ""],
            ["Linea", "Cuadrado", "Cantidad", "Tipo", "Color", "Altura total µm",
             "Diametro µm", "Volumen cm3", "Diametro en mm", "altura en mm"],
        ])

    def _leer_particulas(self, respuesta):
        contenido = io.StringIO(b"".join(respuesta.streaming_content).decode("utf-8-sig"))
        grupos = next(csv.reader(contenido, delimiter=";"))
        self.assertEqual(grupos, [
            "Posición", "", "Conteo", "Morfologia", "", "", "", "", "", "",
        ])
        return list(csv.DictReader(contenido, delimiter=";"))

    def test_media_guarda_nombre_real_mientras_archivo_sigue_uuid(self):
        MediaImagen.objects.create(
            fk_analisis=self.analisis, tipo="ORIGINAL",
            nombre_original="LD C12.png",
            ruta_archivo=self.analisis.ruta_imagen_original.name,
        )
        Particula.objects.create(
            fk_analisis=self.analisis, clase_n1="NO_DETERMINADO",
            clase_n3="AZUL", clase_n4="FIBRA", confianza_n4="0.95",
            area_um2="50", perimetro_um="10", circularidad="0.5",
            convexidad="0.8",
        )
        respuesta = self._exportar()
        fila, = self._leer_particulas(respuesta)
        self.assertEqual(fila["Linea"], "LD")
        self.assertEqual(fila["Cuadrado"], "C12")
        self.assertEqual(fila["Cantidad"], "1")
        self.assertEqual(len(fila), 10)
        self.assertTrue(self.analisis.ruta_imagen_original.name.endswith("f23487f0-uuid.png"))

    def test_sin_media_retrocompatible_nombre_existente(self):
        Particula.objects.create(
            fk_analisis=self.analisis, clase_n1="NO_DETERMINADO",
            clase_n3="ROJO", clase_n4="FRAGMENTO", confianza_n4="0.9",
            area_um2="12", perimetro_um="10", circularidad="0.5",
            convexidad="0.8",
        )
        respuesta = self._exportar()
        fila, = self._leer_particulas(respuesta)
        self.assertEqual((fila["Linea"], fila["Cuadrado"]), ("LC", "C1"))

    def test_seleccion_de_dos_lotes_no_inventa_lote_en_nombre(self):
        otro_lote = Dataset.objects.create(
            fk_usuario=self.usuario, fk_muestra=self.muestra,
            nombre="Segundo lote", version="lote-qa-fechas-2",
        )
        segundo = Analisis.objects.create(
            fk_muestra=self.muestra, fk_dataset=otro_lote,
            fk_usuario=self.usuario, modelo_version="test",
            canal_led="BLANCO", estado="COMPLETADO",
            ruta_imagen_original="analisis/originales/otro-uuid.png",
            nombre_archivo_original="LD C12.png",
        )
        with patch("apps.api.views.timezone.now", return_value=datetime(
            2026, 11, 22, 2, 10, tzinfo=timezone.utc,
        )):
            respuesta = self.client.get("/api/v1/resultados/exportar/", {
                "analisis_ids": f"{self.analisis.pk},{segundo.pk}",
            })
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            respuesta["Content-Disposition"],
            'attachment; filename="microplastscan_resultados_exportado-2026-11-21.csv"',
        )
        grupos, cabecera = list(csv.reader(io.StringIO(
            b"".join(respuesta.streaming_content).decode("utf-8-sig"),
        ), delimiter=";"))
        self.assertEqual(len(grupos), 10)
        self.assertEqual(len(cabecera), 10)

    def test_pdf_y_contexto_conservan_nombre_laboratorio_desde_media(self):
        media = MediaImagen.objects.create(
            fk_analisis=self.analisis, tipo="ORIGINAL",
            nombre_original="LD C12.png",
            ruta_archivo=self.analisis.ruta_imagen_original.name,
        )
        contexto = contexto_informe([self.analisis])
        self.assertEqual(contexto["imagenes"][0]["nombre_original"], "LD C12.png")
        self.assertEqual(contexto["imagenes"][0]["cuadrante_fisico"], "LD / C12")
        html = html_informe([self.analisis])
        self.assertIn("LD C12.png", html)
        self.assertNotIn(str(media.id_media), html)
        self.assertNotIn("analisis/originales/f23487f0-uuid.png", html)
