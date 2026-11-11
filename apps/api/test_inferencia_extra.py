"""Escenarios aislados de inferencia YOLO sin GPU, red ni checkpoint real."""

import hashlib
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from django.test import SimpleTestCase, override_settings
from PIL import Image

from .services.inferencia import ModeloNoDisponibleError, ServicioYOLO


class _TensorFalso:
    def __init__(self, valores):
        self.valores = valores

    def detach(self):
        return self

    def cpu(self):
        return self

    def tolist(self):
        return self.valores


def resultado_simulado(cajas=None, confianzas=None, clases=None, names=None, mascaras=None):
    if cajas is None:
        cajas_yolo = None
    else:
        cajas_yolo = SimpleNamespace(
            xyxy=_TensorFalso(cajas), conf=_TensorFalso(confianzas),
            cls=_TensorFalso(clases),
        )
        cajas_yolo = _CajasSimuladas(cajas_yolo, len(cajas))
    return SimpleNamespace(
        boxes=cajas_yolo,
        masks=SimpleNamespace(xy=mascaras) if mascaras is not None else None,
        names=names or {0: "fibra", 1: "fragmento"},
        plot=lambda: np.zeros((24, 24, 3), dtype=np.uint8),
    )


class _CajasSimuladas:
    def __init__(self, data, longitud):
        self.xyxy = data.xyxy
        self.conf = data.conf
        self.cls = data.cls
        self.longitud = longitud

    def __len__(self):
        return self.longitud


class InferenciaYOLOAisladaTests(SimpleTestCase):
    def setUp(self):
        self.servicio = ServicioYOLO()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.imagen = Path(self.temporary.name) / "microscopia.png"
        Image.new("RGB", (24, 24), color=(0, 0, 240)).save(self.imagen)

    def _analizar_simulado(self, resultado, fallo=None):
        modelo = Mock()
        if fallo:
            modelo.predict.side_effect = fallo
        else:
            modelo.predict.return_value = [resultado]
        self.servicio._version = "yolo-prueba"
        self.servicio._huella = "checkpoint-hash"
        with patch.object(self.servicio, "_cargar", return_value=modelo):
            salida = self.servicio.analizar(self.imagen)
        return salida, modelo

    def test_color_dominante_con_tonos_rgb_y_recorte_vacio(self):
        colores = {
            (0, 0, 0): "NEGRO", (255, 255, 255): "BLANCO", (128, 128, 128): "GRIS",
            (255, 0, 0): "ROJO", (255, 255, 0): "AMARILLO",
            (0, 255, 0): "VERDE", (0, 255, 255): "CIAN",
            (0, 0, 255): "AZUL", (255, 0, 255): "MAGENTA",
        }
        for rgb, esperado in colores.items():
            with self.subTest(color=esperado):
                imagen = Image.new("RGB", (8, 8), color=rgb)
                color, valores = self.servicio._color_dominante(imagen, [0, 0, 8, 8])
                self.assertEqual(color, esperado)
                self.assertEqual(valores, list(rgb))
        imagen = Image.new("RGB", (8, 8), color="blue")
        self.assertEqual(
            self.servicio._color_dominante(imagen, [0, 0, 0, 0]),
            ("INDETERMINADO", [0, 0, 0]),
        )

    def test_sin_detecciones_genera_jpeg_y_resumen_vacio(self):
        salida, modelo = self._analizar_simulado(resultado_simulado())
        self.assertEqual(salida["detecciones"], [])
        self.assertEqual(salida["resumen"], {
            "total": 0, "fibra": 0, "fragmento": 0, "confianza_media": 0.0,
        })
        self.assertTrue(salida["imagen_anotada"].startswith(b"\xff\xd8"))
        self.assertEqual(salida["modelo_version"], "yolo-prueba")
        self.assertEqual(salida["modelo_sha256"], "checkpoint-hash")
        self.assertEqual(modelo.predict.call_args.kwargs["source"], str(self.imagen))

    @override_settings(UM_POR_PIXEL=2.0)
    def test_deteccion_calcula_metricas_e_ignora_cajas_sin_area(self):
        resultado = resultado_simulado(
            cajas=[[0, 0, 10, 20], [5, 5, 5, 20]],
            confianzas=[0.91, 0.99], clases=[0, 1],
        )
        salida, _ = self._analizar_simulado(resultado)
        self.assertEqual(salida["resumen"], {
            "total": 1, "fibra": 1, "fragmento": 0, "confianza_media": 0.91,
        })
        particula = salida["detecciones"][0]
        self.assertEqual(particula["clase"], "fibra")
        self.assertEqual(particula["bbox_xyxy"], [0.0, 0.0, 10.0, 20.0])
        self.assertEqual(particula["area_um2"], 800.0)
        self.assertEqual(particula["perimetro_um"], 120.0)
        self.assertEqual(particula["circularidad"], 0.6981)
        self.assertEqual(particula["color"], "AZUL")
        self.assertEqual(particula["color_rgb"], [0, 0, 240])
        self.assertEqual(particula["fuente_color"], "CAJA")
        self.assertIsNone(particula["segmentacion_xy"])
        self.assertEqual(particula["confianza"], 0.91)

    @override_settings(UM_POR_PIXEL=2.0)
    def test_segmentacion_calcula_rgb_solo_en_pixeles_de_mascara_y_guardara_coordenadas(self):
        # La caja incluye fondo blanco, pero la máscara contiene sólo rojo.
        imagen = Image.new("RGB", (24, 24), (255, 255, 255))
        from PIL import ImageDraw

        ImageDraw.Draw(imagen).rectangle((5, 5, 12, 12), fill=(230, 20, 10))
        imagen.save(self.imagen)
        resultado = resultado_simulado(
            cajas=[[0, 0, 20, 20]], confianzas=[0.93], clases=[1],
            mascaras=[np.asarray([[5, 5], [12, 5], [12, 12], [5, 12]], dtype=float)],
        )
        salida, _ = self._analizar_simulado(resultado)
        deteccion = salida["detecciones"][0]
        self.assertEqual(deteccion["fuente_color"], "MASCARA")
        self.assertEqual(deteccion["color_rgb"], [230, 20, 10])
        self.assertEqual(deteccion["color"], "ROJO")
        self.assertEqual(deteccion["segmentacion_xy"], [[5, 5], [12, 5], [12, 12], [5, 12]])
        self.assertEqual(deteccion["area_um2"], 256.0)
        self.assertEqual(deteccion["perimetro_um"], 56.0)
        self.assertEqual(deteccion["escala_um_por_pixel"], 2.0)

    def test_mascara_invalida_vuelve_a_color_de_caja_sin_fabricar_contorno(self):
        resultado = resultado_simulado(
            cajas=[[0, 0, 20, 20]], confianzas=[0.9], clases=[0],
            mascaras=[np.asarray([[1, 1], [2, 2]], dtype=float)],
        )
        salida, _ = self._analizar_simulado(resultado)
        deteccion = salida["detecciones"][0]
        self.assertEqual(deteccion["fuente_color"], "CAJA")
        self.assertIsNone(deteccion["segmentacion_xy"])

    def test_mascara_grande_reduce_vertices_persistidos_sin_cambiar_calculo_rgb(self):
        puntos = np.asarray([
            [12 + 8 * np.cos(t), 12 + 8 * np.sin(t)]
            for t in np.linspace(0, 2 * np.pi, 1500, endpoint=False)
        ])
        resultado = self.servicio._datos_segmentacion(Image.new("RGB", (24, 24), "blue"), puntos)
        self.assertIsNotNone(resultado)
        self.assertLessEqual(len(resultado["segmentacion_xy"]), 512)
        self.assertEqual(resultado["color_rgb"], [0, 0, 255])

    def test_etiqueta_incompatible_es_error_especifico(self):
        resultado = resultado_simulado(
            cajas=[[0, 0, 10, 10]], confianzas=[0.6], clases=[0],
            names={0: "persona"},
        )
        with self.assertRaisesRegex(ModeloNoDisponibleError, "Etiqueta incompatible"):
            self._analizar_simulado(resultado)

    def test_error_de_predict_se_envuelve_sin_mostrar_traza_interna(self):
        with self.assertRaisesRegex(ModeloNoDisponibleError, "no pudo procesar"):
            self._analizar_simulado(None, fallo=RuntimeError("fallo CUDA interno"))

    def test_checkpoint_inexistente_y_hash_incorrecto_no_se_cargan(self):
        ruta = Path(self.temporary.name) / "pesos-no-existen.pt"
        with patch.object(self.servicio, "_checkpoint_activo", return_value=(ruta, "v", "sig", "")):
            with self.assertRaisesRegex(ModeloNoDisponibleError, "No se encontró"):
                self.servicio._cargar()

        ruta.write_bytes(b"pesos simulados")
        with patch.object(
            self.servicio, "_checkpoint_activo", return_value=(ruta, "v", "sig", "0" * 64)
        ):
            with self.assertRaisesRegex(ModeloNoDisponibleError, "SHA-256"):
                self.servicio._cargar()
        self.assertEqual(self.servicio._calcular_huella(ruta), hashlib.sha256(b"pesos simulados").hexdigest())

    def test_checkpoint_cache_y_recarga(self):
        ruta = Path(self.temporary.name) / "pesos.pt"
        ruta.write_bytes(b"pesos simulados")
        with patch.object(
            self.servicio, "_checkpoint_activo", return_value=(ruta, "v-test", "sig-test", "")
        ), patch("ultralytics.YOLO", return_value=object()) as constructor:
            primero = self.servicio._cargar()
            self.assertIs(self.servicio._cargar(), primero)
            constructor.assert_called_once_with(str(ruta))
            self.servicio.recargar()
            self.assertIsNone(self.servicio._huella)
            self.assertIsNone(self.servicio._firma_checkpoint)
            self.assertIsNone(self.servicio._version)
            self.assertIsNotNone(self.servicio._cargar())
            self.assertEqual(constructor.call_count, 2)

    def test_checkpoint_danado_produce_error_controlado(self):
        ruta = Path(self.temporary.name) / "pesos-danados.pt"
        ruta.write_bytes(b"pesos corruptos")
        with patch.object(
            self.servicio, "_checkpoint_activo", return_value=(ruta, "v", "sig", "")
        ), patch("ultralytics.YOLO", side_effect=RuntimeError("pesos corruptos")):
            with self.assertRaisesRegex(ModeloNoDisponibleError, "No fue posible cargar"):
                self.servicio._cargar()
