import math
from types import SimpleNamespace

from django.test import SimpleTestCase

from .services.inferencia import ServicioYOLO
from .services.mediciones_geometricas import diametro_equivalente_2d, dimensiones_caja_um


class MedicionesConsistentesTests(SimpleTestCase):
    def test_color_marron_y_categorias_previas(self):
        for rgb, color in (
            ([130, 80, 40], "MARRON"), ([210, 190, 40], "AMARILLO"),
            ([200, 30, 30], "ROJO"), ([230, 230, 230], "BLANCO"),
            ([130, 130, 130], "GRIS"), ([20, 20, 20], "NEGRO"),
        ):
            with self.subTest(rgb=rgb):
                self.assertEqual(ServicioYOLO._nombre_color(rgb), color)

    def test_medidas_solo_con_escala_y_geometria_validas(self):
        p = SimpleNamespace(bbox_xyxy=[10, 20, 41.25, 971.65],
                            escala_um_por_pixel=0.5, area_um2=math.pi * 25,
                            segmentacion_xy=[[0, 0], [10, 0], [0, 10]])
        largo, ancho = dimensiones_caja_um(p)
        self.assertAlmostEqual(largo, 475.825)
        self.assertAlmostEqual(ancho, 15.625)
        self.assertAlmostEqual(largo / 1000, 0.475825)
        self.assertAlmostEqual(ancho / 1000, 0.015625)
        self.assertAlmostEqual(diametro_equivalente_2d(p), 10)
        for escala in (None, 0, -1, True, math.inf, math.nan, ""):
            p.escala_um_por_pixel = escala
            self.assertIsNone(dimensiones_caja_um(p))
            self.assertIsNone(diametro_equivalente_2d(p))
        p.escala_um_por_pixel = 0.5
        p.segmentacion_xy = [[0, 0], [1, 1], [2, 2]]
        self.assertIsNone(diametro_equivalente_2d(p))
        p.bbox_xyxy = [-1e308, 0, 1e308, 1]
        self.assertIsNone(dimensiones_caja_um(p))
