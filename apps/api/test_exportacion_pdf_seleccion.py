"""El PDF parcial contiene únicamente las detecciones elegidas y sus marcas."""

import base64
import io
import tempfile
from datetime import date
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from pypdf import PdfReader

from .models import Analisis, Casilla, Dataset, Muestra, Particula, Rol, Usuario
from .services.reportes_pdf import contexto_informe, generar_pdf, html_informe


class ExportacionPdfSeleccionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        usuario = Usuario.objects.create_user(
            "pdf-seleccion", "seleccion@example.invalid", "TestPassword123!",
            nombres="Ana", apellidos="Selección",
            fk_rol=Rol.objects.create(nombre="INVESTIGADOR"),
        )
        muestra = Muestra.objects.create(
            fk_usuario=usuario, codigo="PDF-PARCIAL", punto_monitoreo="Arequipa",
            fecha_colecta=date(2026, 11, 22),
        )
        dataset = Dataset.objects.create(
            fk_usuario=usuario, fk_muestra=muestra, nombre="PDF selección", version="1",
        )
        cls.analisis = []
        for indice in range(1, 4):
            cls.analisis.append(Analisis.objects.create(
                fk_usuario=usuario, fk_muestra=muestra, fk_dataset=dataset,
                modelo_version="modelo-excluido" if indice == 2 else "modelo-incluido",
                canal_led="ROJO" if indice == 2 else "AZUL",
                estado="ERROR" if indice == 2 else "COMPLETADO",
                nombre_archivo_original=f"LC C{indice}.png",
                estado_casillas="COMPLETADO", modelo_casillas_version=f"aux-{indice}",
            ))
        cls.a1, cls.a2, cls.a3 = cls.analisis
        cls.c1 = Casilla.objects.create(
            fk_analisis=cls.a1, indice=1, etiqueta="Casilla seleccionada",
            bbox_xyxy=[10, 10, 130, 80], confianza="0.9500",
        )
        cls.c2 = Casilla.objects.create(
            fk_analisis=cls.a1, indice=2, etiqueta="Casilla excluida",
            bbox_xyxy=[150, 80, 230, 150], confianza="0.0500",
        )
        casilla_a2 = Casilla.objects.create(
            fk_analisis=cls.a2, indice=1, etiqueta="Casilla imagen excluida",
            bbox_xyxy=[0, 0, 200, 150], confianza="0.0600",
        )
        cls.c3 = Casilla.objects.create(
            fk_analisis=cls.a3, indice=1, etiqueta="Casilla tercera imagen",
            bbox_xyxy=[10, 20, 90, 100], confianza="0.8500",
        )
        datos = {
            "area_um2": "20.00", "perimetro_um": "20.00",
            "circularidad": "0.8000", "convexidad": "0.9000",
            "clase_n1": "NO_DETERMINADO", "clase_n3": "AZUL", "clase_n4": "FIBRA",
            "confianza_n4": "0.8000", "bbox_xyxy": [20, 20, 70, 70],
            "escala_um_por_pixel": "0.500000", "color_rgb": [11, 77, 190],
        }
        cls.mascara = Particula.objects.create(
            id_particula=81101, fk_analisis=cls.a1, fk_casilla=cls.c1, **datos,
            segmentacion_xy=[[20, 20], [70, 20], [70, 70], [20, 70]],
            fuente_color="MASCARA",
        )
        cls.excluida = Particula.objects.create(
            id_particula=81102, fk_analisis=cls.a1, fk_casilla=cls.c1,
            **{**datos, "area_um2": "900.00", "confianza_n4": "0.1000",
               "bbox_xyxy": [80, 20, 120, 70], "clase_n4": "EXCLUIDA",
               "clase_n3": "MAGENTA_EXCLUIDO", "color_rgb": [203, 4, 173]},
        )
        cls.excluida_casilla = Particula.objects.create(
            id_particula=81103, fk_analisis=cls.a1, fk_casilla=cls.c2,
            **{**datos, "area_um2": "400.00", "confianza_n4": "0.0500",
               "bbox_xyxy": [160, 90, 210, 130], "clase_n4": "EXCLUIDA_OTRA",
               "escala_um_por_pixel": None},
        )
        cls.excluida_imagen = Particula.objects.create(
            id_particula=81104, fk_analisis=cls.a2, fk_casilla=casilla_a2,
            **{**datos, "area_um2": "700.00", "confianza_n4": "0.0300"},
            segmentacion_xy=[[20, 20], [70, 20], [70, 70], [20, 70]],
            fuente_color="MASCARA",
        )
        cls.caja = Particula.objects.create(
            id_particula=81105, fk_analisis=cls.a3, fk_casilla=cls.c3,
            **{**datos, "area_um2": "80.00", "confianza_n4": "0.2000",
               "bbox_xyxy": [20, 30, 70, 70], "clase_n4": "FRAGMENTO",
               "clase_n3": "VERDE", "escala_um_por_pixel": None},
        )

    def setUp(self):
        directorio = tempfile.TemporaryDirectory()
        self.addCleanup(directorio.cleanup)
        configuracion = override_settings(MEDIA_ROOT=directorio.name)
        configuracion.enable()
        self.addCleanup(configuracion.disable)
        self.ids = {self.mascara.pk, self.caja.pk}

    def guardar_imagen(self, analisis, campo, *, color=(250, 250, 250), tamano=(300, 180)):
        contenido = io.BytesIO()
        with Image.new("RGB", tamano, color=color) as imagen:
            imagen.save(contenido, format="PNG")
        getattr(analisis, campo).save("prueba.png", ContentFile(contenido.getvalue()))

    def leer_miniatura(self, contexto, indice=0):
        vista = contexto["imagenes"][indice]["vista"]
        self.assertTrue(vista.startswith("data:image/jpeg;base64,"))
        return Image.open(io.BytesIO(base64.b64decode(vista.split(",", 1)[1])))

    def test_estadisticas_y_filas_solo_incluyen_particulas_seleccionadas(self):
        contexto = contexto_informe(self.analisis, particula_ids=self.ids)
        self.assertTrue(contexto["seleccion_parcial"])
        self.assertEqual([fila["id"] for fila in contexto["filas"]], [81101, 81105])
        self.assertEqual(contexto["total_particulas"], 2)
        self.assertEqual(contexto["confianza_mediana"], "0.50")
        self.assertEqual(contexto["area_mediana"], "50.0")
        self.assertEqual(contexto["requieren_revision"], 1)
        self.assertEqual(contexto["sin_calibracion"], 1)
        self.assertEqual(contexto["total_mascaras"], 1)
        self.assertEqual(contexto["distribucion"], [
            {"forma": "Fibra", "total": 1, "porcentaje": 50.0},
            {"forma": "Fragmento", "total": 1, "porcentaje": 50.0},
        ])
        self.assertEqual(contexto["colores_resumen"], [
            {"color": "Azul", "total": 1}, {"color": "Verde", "total": 1},
        ])
        self.assertEqual([fila["rgb"] for fila in contexto["filas"]], [
            "11, 77, 190", "11, 77, 190",
        ])
        self.assertEqual(contexto["modelos"], "modelo-incluido")
        self.assertEqual(contexto["canales"], "AZUL")

    def test_imagenes_y_casillas_sin_seleccion_se_omiten_sin_renumerar(self):
        contexto = contexto_informe(self.analisis, particula_ids=self.ids)
        self.assertEqual([imagen["indice"] for imagen in contexto["imagenes"]], [1, 3])
        self.assertEqual([imagen["total"] for imagen in contexto["imagenes"]], [1, 1])
        self.assertEqual(contexto["total_imagenes"], 2)
        self.assertEqual(contexto["imagenes_completadas"], 2)
        self.assertEqual(contexto["imagenes_fallidas"], 0)
        self.assertEqual(contexto["imagenes_pendientes"], 0)
        self.assertEqual(contexto["total_casillas"], 2)
        self.assertEqual([fila["id"] for fila in contexto["filas_casillas"]], [
            self.c1.pk, self.c3.pk,
        ])
        self.assertEqual([fila["cantidad"] for fila in contexto["filas_casillas"]], [1, 1])
        self.assertEqual([fila["id"] for fila in contexto["filas_particulas_casillas"]], [
            self.mascara.pk, self.caja.pk,
        ])
        self.assertEqual([imagen["contadas_en_casillas"] for imagen in contexto["imagenes"]], [1, 1])

    def test_filas_laboratorio_solo_seleccionadas_con_posicion_unidades_y_volumen_ausente(self):
        self.mascara.bbox_xyxy = [20, 20, 40, 70]
        self.mascara.save(update_fields=["bbox_xyxy"])
        filas = contexto_informe(self.analisis, particula_ids=self.ids)["filas"]
        self.assertEqual([fila["id"] for fila in filas], [81101, 81105])
        self.assertEqual(sum(fila["cantidad"] for fila in filas), 2)
        self.assertEqual(
            [(fila["linea"], fila["cuadrado"], fila["tipo"], fila["color"]) for fila in filas],
            [("LC", "C1", "FIBRA", "AZUL"), ("LC", "C3", "FRAGMENTO", "VERDE")],
        )
        campos = ("altura_total_um", "diametro_um", "volumen_cm3", "diametro_mm", "altura_mm")
        self.assertEqual([filas[0][campo] for campo in campos], [
            "25.000", "10.000", "—", "0.010000", "0.025000",
        ])
        self.assertEqual([filas[1][campo] for campo in campos], ["—"] * 5)
        html = html_informe(self.analisis, particula_ids=self.ids)
        tabla = html.split('<table class="table lab-table" repeat="2">', 1)[1].split("</table>", 1)[0]
        self.assertEqual(tabla.count('<td class="lab-code">1</td>'), 2)
        self.assertIn('<td class="value">FIBRA</td>', tabla)
        self.assertIn('<td class="value">FRAGMENTO</td>', tabla)
        self.assertNotIn("#", tabla)
        self.assertNotIn("Revisar", tabla)
        for excluida in (self.excluida, self.excluida_casilla, self.excluida_imagen):
            self.assertNotIn(f"#{excluida.pk}", tabla)
        self.assertNotIn("C2", tabla)

    def test_casillas_se_recalculan_por_geometria_sin_conteos_legacy_ni_escrituras(self):
        # Asociación histórica errónea: la máscara pertenece geométricamente a c1.
        self.mascara.fk_casilla = self.c2
        self.mascara.save(update_fields=["fk_casilla"])
        contexto = contexto_informe(self.analisis, particula_ids={self.mascara.pk})
        self.assertEqual(contexto["filas_casillas"][0]["id"], self.c1.pk)
        self.assertEqual(contexto["filas_casillas"][0]["cantidad"], 1)
        self.assertEqual(contexto["filas_particulas_casillas"][0]["casilla"], self.c1.etiqueta)
        self.mascara.refresh_from_db()
        self.assertEqual(self.mascara.fk_casilla_id, self.c2.pk)
        self.assertEqual(Particula.objects.count(), 5)

    def test_particula_seleccionada_fuera_de_casillas_conserva_fila_sin_sumar(self):
        self.caja.bbox_xyxy = [180, 100, 250, 150]
        self.caja.save(update_fields=["bbox_xyxy"])
        contexto = contexto_informe(self.analisis, particula_ids={self.caja.pk})
        self.assertEqual(contexto["total_particulas"], 1)
        self.assertEqual(contexto["filas"][0]["id"], self.caja.pk)
        self.assertEqual(contexto["filas_casillas"], [])
        self.assertEqual(contexto["filas_particulas_casillas"], [])
        self.assertEqual(contexto["imagenes"][0]["contadas_en_casillas"], 0)

    def test_seleccion_vacia_o_ids_fuera_del_alcance_no_amplian_el_documento(self):
        for ids in (set(), {999999}, {self.excluida_imagen.pk}):
            with self.subTest(ids=ids):
                contexto = contexto_informe([self.a1], particula_ids=ids)
                self.assertTrue(contexto["seleccion_parcial"])
                self.assertEqual(contexto["total_particulas"], 0)
                self.assertEqual(contexto["imagenes"], [])
                self.assertEqual(contexto["filas"], [])
                self.assertEqual(contexto["filas_casillas"], [])
                self.assertEqual(contexto["distribucion"], [])
                self.assertEqual(contexto["colores_resumen"], [])
                self.assertEqual(contexto["confianza_mediana"], "—")
                self.assertEqual(contexto["area_mediana"], "—")

    def test_html_identifica_subconjunto_y_conserva_detalle_antes_del_resumen(self):
        html = html_informe(self.analisis, particula_ids=self.ids)
        for texto in (
            "Selección parcial", "2 detección(es) seleccionada(s)", "subconjunto",
            "Solo detecciones seleccionadas", "#81101", "#81105", "aux-1", "aux-3",
        ):
            self.assertIn(texto, html)
        for texto in (
            "#81102", "#81103", "#81104", "Excluida", "Magenta excluido",
            "203, 4, 173", "Casilla excluida", "modelo-excluido", "aux-2",
            "Conjunto completo del lote", "/private-media/",
        ):
            self.assertNotIn(texto, html)
        self.assertLess(html.index("Detalle de detecciones"), html.index("Resumen cuantitativo"))
        self.assertLess(html.index("Resumen cuantitativo"), html.index("Registro visual"))
        self.assertIn("solo la caja de detección", html)

    def test_pdf_real_excluye_registros_y_usa_imagen_original_con_marcas_filtradas(self):
        self.guardar_imagen(self.a1, "ruta_imagen_original")
        self.guardar_imagen(self.a1, "ruta_imagen_segmentada", color=(240, 12, 12))
        pdf = generar_pdf(self.analisis, particula_ids=self.ids)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        lector = PdfReader(io.BytesIO(pdf))
        paginas = [pagina.extract_text() for pagina in lector.pages]
        texto = " ".join(paginas)
        pagina_titulo = next(pagina for pagina in paginas if "Detalle de detecciones" in pagina)
        self.assertIn("Posición", pagina_titulo)
        for valor in ("Selección parcial", "subconjunto", "#81101", "#81105"):
            self.assertIn(valor, texto)
        for valor in ("#81102", "#81103", "#81104", "Excluida", "modelo-excluido"):
            self.assertNotIn(valor, texto)
        # La miniatura también se valida con los bytes que consume el motor PDF.
        # pypdf.pages.images usa Image.open(fp=...), incompatible con el parche
        # global de PIL aplicado por Ultralytics durante otras pruebas de la suite.
        # No depender del estado global del decodificador externo.
        contexto = contexto_informe(self.analisis, particula_ids=self.ids)
        self.assertEqual(len([item for item in contexto["imagenes"] if item["vista"]]), 1)
        with self.leer_miniatura(contexto) as imagen:
            self.assertGreater(min(imagen.getpixel((100, 45))[:3]), 240)
            self.assertLess(imagen.getpixel((45, 45))[0], 235)

    def test_miniatura_parcial_ignora_anotada_y_solo_superpone_mascara_elegida(self):
        self.guardar_imagen(self.a1, "ruta_imagen_original")
        self.guardar_imagen(self.a1, "ruta_imagen_segmentada", color=(240, 12, 12))
        contexto = contexto_informe(self.analisis, particula_ids={self.mascara.pk})
        with self.leer_miniatura(contexto) as imagen:
            self.assertGreater(min(imagen.getpixel((100, 45))), 240)
            self.assertGreater(min(imagen.getpixel((180, 110))), 240)
            self.assertLess(imagen.getpixel((45, 45))[0], 235)
        with self.leer_miniatura(contexto_informe(self.analisis)) as imagen_legacy:
            self.assertLess(imagen_legacy.getpixel((100, 45))[1], 30)

    def test_modelo_detect_dibuja_caja_sin_relleno_que_simule_mascara(self):
        self.guardar_imagen(self.a3, "ruta_imagen_original")
        contexto = contexto_informe(self.analisis, particula_ids={self.caja.pk})
        with self.leer_miniatura(contexto) as imagen:
            self.assertGreater(min(imagen.getpixel((45, 55))), 240)
            borde = [imagen.getpixel((x, 55)) for x in range(19, 23)]
            self.assertTrue(any(rojo < 200 and verde > rojo + 15 for rojo, verde, _ in borde))
        self.assertIsNone(Particula.objects.get(pk=self.caja.pk).segmentacion_xy)

    def test_mascara_invalida_usa_caja_sin_fingir_poligono(self):
        self.guardar_imagen(self.a1, "ruta_imagen_original")
        for vertices in (
            [[20, 20], [40, 40], [70, 70]],
            [[20, "NaN"], [70, 20], [70, 70]],
            [[20, 20], [70], [70, 70]],
        ):
            with self.subTest(vertices=vertices):
                self.mascara.segmentacion_xy = vertices
                self.mascara.save(update_fields=["segmentacion_xy"])
                contexto = contexto_informe(self.analisis, particula_ids={self.mascara.pk})
                with self.leer_miniatura(contexto) as imagen:
                    self.assertGreater(min(imagen.getpixel((45, 55))), 240)

    def test_original_ausente_o_corrupto_no_recurre_a_anotada_con_excluidas(self):
        self.guardar_imagen(self.a1, "ruta_imagen_segmentada", color=(240, 12, 12))
        for original in (None, b"imagen-corrupta"):
            with self.subTest(original=original):
                if original is None:
                    self.a1.ruta_imagen_original = "analisis/originales/inexistente.png"
                    self.a1.save(update_fields=["ruta_imagen_original"])
                else:
                    self.a1.ruta_imagen_original.save("corrupta.png", ContentFile(original))
                contexto = contexto_informe(self.analisis, particula_ids={self.mascara.pk})
                self.assertIsNone(contexto["imagenes"][0]["vista"])
                html = html_informe(self.analisis, particula_ids={self.mascara.pk})
                self.assertIn("Imagen no disponible.", html)
                self.assertNotIn("data:image", html)
                self.assertNotIn("analisis/originales/", html)
                pdf = PdfReader(io.BytesIO(generar_pdf(
                    self.analisis, particula_ids={self.mascara.pk},
                )))
                self.assertFalse(any(list(pagina.images) for pagina in pdf.pages))

    def test_miniatura_respeta_limites_y_no_expone_rutas_privadas(self):
        self.guardar_imagen(self.a1, "ruta_imagen_original", tamano=(1700, 1240))
        contexto = contexto_informe(self.analisis, particula_ids={self.mascara.pk})
        with self.leer_miniatura(contexto) as imagen:
            self.assertEqual(imagen.size, (850, 620))
        html = html_informe(self.analisis, particula_ids={self.mascara.pk})
        self.assertNotIn(self.a1.ruta_imagen_original.name, html)
        self.assertNotIn(self.a1.ruta_imagen_original.path, html)
        self.assertNotIn("/private-media/", html)

    def test_none_mantiene_el_reporte_legacy_completo(self):
        ahora = timezone.now()
        with patch("apps.api.services.reportes_pdf.timezone.now", return_value=ahora):
            completo = contexto_informe(self.analisis)
            explicito = contexto_informe(self.analisis, particula_ids=None)
            self.assertEqual(completo, explicito)
            self.assertEqual(
                html_informe(self.analisis), html_informe(self.analisis, particula_ids=None),
            )
        self.assertFalse(completo["seleccion_parcial"])
        self.assertEqual(completo["total_particulas"], 5)
        self.assertEqual(completo["total_imagenes"], 3)
        self.assertEqual(completo["total_casillas"], 4)
        self.assertEqual(completo["imagenes_fallidas"], 1)
        html = html_informe(self.analisis)
        self.assertIn("Conjunto completo del lote", html)
        self.assertIn("#81102", html)
        self.assertNotIn("Selección parcial", html)

    def test_seleccion_total_normalizada_a_none_conserva_anotada_e_imagenes_vacias(self):
        # La API pasa None cuando los IDs elegidos cubren todas las partículas.
        # Se conserva el lote íntegro, incluidas las imágenes sin detecciones.
        sin_particulas = Analisis.objects.create(
            fk_usuario=self.a1.fk_usuario, fk_muestra=self.a1.fk_muestra,
            fk_dataset=self.a1.fk_dataset, modelo_version="modelo-sin-detecciones",
            canal_led="BLANCO", estado="COMPLETADO", nombre_archivo_original="LC C4.png",
        )
        analisis = [*self.analisis, sin_particulas]
        self.guardar_imagen(self.a1, "ruta_imagen_original")
        self.guardar_imagen(self.a1, "ruta_imagen_segmentada", color=(240, 12, 12))
        self.guardar_imagen(sin_particulas, "ruta_imagen_segmentada", color=(12, 180, 20))

        contexto = contexto_informe(analisis, particula_ids=None)
        self.assertFalse(contexto["seleccion_parcial"])
        self.assertEqual(contexto["total_particulas"], 5)
        self.assertEqual(contexto["total_imagenes"], 4)
        self.assertEqual(contexto["imagenes"][-1]["id"], sin_particulas.pk)
        self.assertEqual(contexto["imagenes"][-1]["total"], 0)
        self.assertEqual(contexto["confianza_mediana"], "0.10")
        self.assertEqual(contexto["area_mediana"], "400.0")
        self.assertEqual(contexto["total_casillas"], 4)
        with self.leer_miniatura(contexto) as anotada:
            self.assertLess(anotada.getpixel((100, 45))[1], 30)
        with self.leer_miniatura(contexto, indice=3) as anotada_sin_particulas:
            self.assertGreater(anotada_sin_particulas.getpixel((100, 45))[1], 150)

        lector = PdfReader(io.BytesIO(generar_pdf(analisis, particula_ids=None)))
        texto = " ".join(pagina.extract_text() for pagina in lector.pages)
        self.assertIn("Conjunto completo del lote", texto)
        self.assertIn("modelo-sin-detecciones", texto)
        self.assertIn("#81102", texto)
        self.assertNotIn("Selección parcial", texto)
        self.assertEqual(sum(len(pagina.images) for pagina in lector.pages), 2)
