"""Regresiones sobre RGB robusto y estimaciones volumétricas no automáticas."""

import math
from types import SimpleNamespace

import numpy as np
from django.test import SimpleTestCase
from PIL import Image, ImageDraw

from .services.inferencia import ServicioYOLO
from .services.mediciones_geometricas import estimar_volumen_particula


def particula(**cambios):
    datos = {
        "clase_n4": "FRAGMENTO",
        "area_um2": math.pi * 100,
        "escala_um_por_pixel": 0.5,
        "segmentacion_xy": [[0, 0], [10, 0], [10, 10], [0, 10]],
        "bbox_xyxy": [0, 0, 10, 10],
    }
    datos.update(cambios)
    return SimpleNamespace(**datos)


class ColorRobustoTests(SimpleTestCase):
    def test_mascara_mediana_resiste_reflejos_que_desplazarian_media(self):
        imagen = Image.new("RGB", (36, 36), (230, 20, 10))
        # Reflejos blancos dentro de la máscara: la media pierde saturación,
        # la mediana conserva el valor que realmente domina el área visible.
        ImageDraw.Draw(imagen).rectangle((5, 4, 18, 29), fill="white")
        datos = ServicioYOLO._datos_segmentacion(
            imagen, np.array([[2, 2], [32, 2], [32, 32], [2, 32]], dtype=float)
        )
        self.assertEqual(datos["color_rgb"], [230, 20, 10])
        self.assertEqual(ServicioYOLO._nombre_color(datos["color_rgb"]), "ROJO")

    def test_mascara_bicolor_sin_dominante_no_fabrica_color_intermedio(self):
        imagen = Image.new("RGB", (32, 32), "red")
        ImageDraw.Draw(imagen).rectangle((16, 0, 31, 31), fill="blue")
        datos = ServicioYOLO._datos_segmentacion(
            imagen, np.array([[2, 2], [29, 2], [29, 29], [2, 29]], dtype=float)
        )
        self.assertGreater(datos["area_px"], 0)
        self.assertIsNone(datos["color_rgb"])
        self.assertEqual(ServicioYOLO._nombre_color(datos["color_rgb"]), "INDETERMINADO")

    def test_caja_toma_centro_antes_que_fondo_externo(self):
        imagen = Image.new("RGB", (64, 64), "white")
        ImageDraw.Draw(imagen).rectangle((16, 16, 47, 47), fill=(200, 30, 20))
        color, rgb = ServicioYOLO._color_dominante(imagen, [0, 0, 64, 64])
        self.assertEqual((color, rgb), ("ROJO", [200, 30, 20]))

    def test_caja_heterogenea_se_abstiene_en_vez_de_inventar_morado(self):
        imagen = Image.new("RGB", (40, 40), "red")
        ImageDraw.Draw(imagen).rectangle((20, 0, 39, 39), fill="blue")
        self.assertEqual(
            ServicioYOLO._color_dominante(imagen, [0, 0, 40, 40]),
            ("INDETERMINADO", None),
        )

    def test_caja_fuera_de_imagen_no_anade_pixeles_negros_artificiales(self):
        imagen = Image.new("RGB", (10, 10), "blue")
        self.assertEqual(
            ServicioYOLO._color_dominante(imagen, [-20, -10, 7, 7]),
            ("AZUL", [0, 0, 255]),
        )

    def test_clasificacion_neutral_bajo_poca_luz_y_color_sin_datos(self):
        self.assertEqual(ServicioYOLO._nombre_color([3, 3, 20]), "NEGRO")
        self.assertEqual(ServicioYOLO._nombre_color(None), "INDETERMINADO")


class EstimacionVolumenTests(SimpleTestCase):
    def test_esfera_solo_si_analista_verifico_morfologia_y_area_de_mascara(self):
        base = particula()
        self.assertIsNone(estimar_volumen_particula(base))
        self.assertIsNone(
            estimar_volumen_particula(base, hipotesis_geometrica="ESFERA")
        )
        resultado = estimar_volumen_particula(
            base, hipotesis_geometrica="ESFERA", morfologia_verificada=True
        )
        self.assertEqual(resultado["estado"], "ESTIMADO")
        self.assertEqual(resultado["modelo_geometrico"], "ESFERA")
        self.assertEqual(resultado["fuente_area"], "MASCARA")
        self.assertAlmostEqual(resultado["radio_equivalente_um"], 10)
        self.assertAlmostEqual(resultado["volumen_um3"], 4 * math.pi * 1000 / 3)
        self.assertAlmostEqual(resultado["volumen_cm3"], 4 * math.pi * 1e-9 / 3)

    def test_esfera_no_se_extiende_automaticamente_a_fibras(self):
        self.assertIsNone(estimar_volumen_particula(
            particula(clase_n4="FIBRA"),
            hipotesis_geometrica="ESFERA", morfologia_verificada=True,
        ))

    def test_cilindro_requiere_longitud_eje_y_diametro_transversal(self):
        fibra = particula(clase_n4="FIBRA", bbox_xyxy=[0, 0, 100, 10])
        parametros = {"hipotesis_geometrica": "CILINDRO", "morfologia_verificada": True}
        self.assertIsNone(estimar_volumen_particula(fibra, **parametros))
        self.assertIsNone(
            estimar_volumen_particula(fibra, longitud_eje_px=100, **parametros)
        )
        estimado = estimar_volumen_particula(
            fibra, longitud_eje_px=100, diametro_transversal_px=10, **parametros
        )
        self.assertEqual(estimado["longitud_eje_um"], 50)
        self.assertEqual(estimado["diametro_transversal_um"], 5)
        self.assertAlmostEqual(estimado["volumen_um3"], math.pi * 2.5**2 * 50)
        self.assertAlmostEqual(estimado["volumen_cm3"], math.pi * 2.5**2 * 50e-12)

    def test_volumen_se_abstiene_sin_mascara_o_calibracion(self):
        opciones = [
            {"segmentacion_xy": None},
            {"segmentacion_xy": []},
            {"segmentacion_xy": [[1, 1], [1, 1], [1, 1]]},
            {"segmentacion_xy": [[0, 0], [1, 1], [2, 2]]},
            {"segmentacion_xy": [[0, 0], [float("nan"), 1], [1, 2]]},
            {"escala_um_por_pixel": None},
            {"escala_um_por_pixel": 0},
            {"escala_um_por_pixel": float("nan")},
            {"escala_um_por_pixel": float("inf")},
            {"escala_um_por_pixel": True},
            {"area_um2": 0},
            {"area_um2": float("nan")},
            {"area_um2": -100},
            {"area_um2": 1e308},
        ]
        for cambios in opciones:
            with self.subTest(datos=cambios):
                self.assertIsNone(estimar_volumen_particula(
                    particula(**cambios),
                    hipotesis_geometrica="ESFERA",
                    morfologia_verificada=True,
                ))

    def test_cilindro_no_acepta_medidas_no_finitas_ni_diametro_mayor_que_longitud(self):
        fibra = particula(clase_n4="FIBRA")
        for longitud, diametro in [
            (0, 10), (10, 10), (10, 20), (float("inf"), 10),
            (100, float("nan")), (True, 1), (20, None),
        ]:
            with self.subTest(longitud=longitud, diametro=diametro):
                self.assertIsNone(estimar_volumen_particula(
                    fibra,
                    hipotesis_geometrica="CILINDRO",
                    morfologia_verificada=True,
                    longitud_eje_px=longitud,
                    diametro_transversal_px=diametro,
                ))

    def test_clase_o_modelo_incompatibles_no_generan_volumen(self):
        for clase, hipotesis in [
            ("FRAGMENTO", "CILINDRO"), ("FIBRA", "ESFERA"),
            ("FRAGMENTO", "ELIPSOIDE"), ("MINERAL", "ESFERA"),
        ]:
            with self.subTest(clase=clase, hipotesis=hipotesis):
                self.assertIsNone(estimar_volumen_particula(
                    particula(clase_n4=clase),
                    hipotesis_geometrica=hipotesis,
                    morfologia_verificada=True,
                    longitud_eje_px=100,
                    diametro_transversal_px=10,
                ))
