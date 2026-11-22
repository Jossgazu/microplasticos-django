"""Trazabilidad del CSV científico sin modificar el CSV histórico de laboratorio."""

import csv
import io

from .models import Analisis, Casilla, Particula
from .tests import APIBaseTestCase


class CsvCientificoTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        self.autenticar()
        self.analisis = Analisis.objects.create(
            fk_usuario=self.usuario,
            fk_muestra=self.muestra,
            nombre_archivo_original="LC C10.png",
            modelo_version="modelo-qa",
            canal_led="BLANCO",
            estado="COMPLETADO",
            estado_casillas="COMPLETADO",
        )
        self.casilla = Casilla.objects.create(
            fk_analisis=self.analisis, indice=1, etiqueta="Casilla 1",
            bbox_xyxy=[0, 0, 30, 30], confianza="0.9500",
        )

    def _particula(self, **overrides):
        data = dict(
            fk_analisis=self.analisis,
            area_um2="100.00", perimetro_um="40.00",
            circularidad="0.7500", convexidad="0.8800",
            clase_n1="NO_DETERMINADO", clase_n3="AZUL",
            clase_n4="FIBRA", confianza_n4="0.9000",
            bbox_xyxy=[5, 5, 15, 25],
            segmentacion_xy=[[5, 5], [15, 5], [15, 25], [5, 25]],
            escala_um_por_pixel="0.500000",
            color_rgb=[20, 40, 200], fuente_color="MASCARA",
        )
        data.update(overrides)
        return Particula.objects.create(**data)

    def _exportar(self, formato):
        respuesta = self.client.get("/api/v1/resultados/exportar/", {
            "analisis_ids": str(self.analisis.pk), "formato": formato,
        })
        self.assertEqual(respuesta.status_code, 200)
        contenido = io.StringIO(b"".join(respuesta.streaming_content).decode("utf-8-sig"))
        if formato == "laboratorio":
            self.assertEqual(next(csv.reader(contenido, delimiter=";")), [
                "Posición", "", "Conteo", "Morfologia", "", "", "", "", "", "",
            ])
        return list(csv.DictReader(contenido, delimiter=";"))

    def test_tiene_identificadores_fisicos_y_yolo_sin_confundirlos(self):
        valida = self._particula()
        excluida = self._particula(
            bbox_xyxy=[90, 90, 120, 120],
            segmentacion_xy=None, escala_um_por_pixel=None,
            color_rgb=None,
        )
        filas = self._exportar("cientifico")
        self.assertEqual(len(filas), 2)
        self.assertEqual([int(row["id_particula"]) for row in filas], [valida.pk, excluida.pk])
        self.assertEqual([row["contada_en_casilla"] for row in filas], ["1", "0"])
        self.assertEqual([row["casilla_yolo_ordinal"] for row in filas], ["1", ""])
        self.assertEqual([row["id_casilla_yolo"] for row in filas], [str(self.casilla.pk), ""])
        self.assertEqual([row["linea_fisica_archivo"] for row in filas], ["LC", "LC"])
        self.assertEqual([row["cuadrante_fisico_archivo"] for row in filas], ["C10", "C10"])
        self.assertEqual(filas[0]["nombre_imagen"], "LC C10.png")
        self.assertEqual(filas[0]["longitud_caja_um"], "10.000")
        self.assertEqual(filas[0]["ancho_caja_um"], "5.000")
        self.assertEqual(filas[0]["color_rgb"], "[20, 40, 200]")
        self.assertAlmostEqual(float(filas[0]["diametro_equivalente_2d_um"]), 11.284, delta=0.001)
        self.assertEqual(filas[1]["diametro_equivalente_2d_um"], "")
        self.assertEqual(filas[1]["volumen_estimado_cm3"], "")

    def test_codigo_fisico_no_inferido_ni_volumen_inventado(self):
        self.analisis.nombre_archivo_original = "imagen-de-laboratorio.png"
        self.analisis.save(update_fields=["nombre_archivo_original"])
        self._particula(clase_n4="FRAGMENTO", segmentacion_xy=None, escala_um_por_pixel=None)
        fila, = self._exportar("cientifico")
        self.assertEqual(fila["linea_fisica_archivo"], "")
        self.assertEqual(fila["cuadrante_fisico_archivo"], "")
        self.assertEqual(fila["volumen_estimado_cm3"], "")
        self.assertEqual(fila["metodo_volumen"], "")
        self.assertEqual(fila["diametro_equivalente_2d_um"], "")
        laboratorio, = self._exportar("laboratorio")
        self.assertEqual(len(laboratorio), 10)
        self.assertEqual(laboratorio["Volumen cm3"], "")
        self.assertEqual(laboratorio["altura en mm"], "")

    def test_sin_evaluacion_no_equivale_a_cero_contabilizado(self):
        self.casilla.delete()
        self.analisis.estado_casillas = "NO_CONFIGURADO"
        self.analisis.save(update_fields=["estado_casillas"])
        self._particula()
        fila, = self._exportar("cientifico")
        self.assertEqual(fila["contada_en_casilla"], "")
        self.assertEqual(fila["estado_detector_casillas"], "NO_CONFIGURADO")
