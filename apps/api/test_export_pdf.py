"""Contrato y aislamiento de la exportación PDF/HTML estandarizada."""

import io
import re
import tempfile
from datetime import date
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image
from pypdf import PdfReader
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Analisis, Casilla, Dataset, MediaImagen, Muestra, Particula, Rol, Usuario
from .services.reportes_pdf import contexto_informe, html_informe

PDF = "/api/v1/resultados/exportar/pdf/"
HTML = "/api/v1/resultados/exportar/vista-previa/"


def dataset_pdf(pk):
    return f"/api/v1/datasets-analisis/{pk}/reporte/pdf/"


def dataset_html(pk):
    return f"/api/v1/datasets-analisis/{pk}/reporte/vista-previa/"


class ExportacionPdfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        rol_inv = Rol.objects.create(nombre="INVESTIGADOR")
        rol_admin = Rol.objects.create(nombre="ADMINISTRADOR")
        cls.owner = Usuario.objects.create_user(
            "pdf-owner", "pdf-owner@example.invalid", "TestPassword123!",
            nombres="Ana", apellidos="Prueba", fk_rol=rol_inv,
        )
        cls.other = Usuario.objects.create_user(
            "pdf-other", "pdf-other@example.invalid", "TestPassword123!",
            nombres="Otro", apellidos="Usuario", fk_rol=rol_inv,
        )
        cls.admin = Usuario.objects.create_user(
            "pdf-admin", "pdf-admin@example.invalid", "TestPassword123!",
            nombres="Admin", apellidos="Reporte", fk_rol=rol_admin,
        )
        cls.muestra = Muestra.objects.create(
            fk_usuario=cls.owner, codigo="PDF-01", punto_monitoreo="Moquegua <script>alert(1)</script>",
            fecha_colecta=date(2026, 11, 10),
        )
        cls.dataset = Dataset.objects.create(
            fk_usuario=cls.owner, fk_muestra=cls.muestra,
            nombre="Lote PDF-01", version="lote-pdf-01",
        )
        cls.a1 = Analisis.objects.create(
            fk_usuario=cls.owner, fk_muestra=cls.muestra, fk_dataset=cls.dataset,
            modelo_version="YOLO11-seg", canal_led="AZUL", estado="COMPLETADO",
        )
        cls.a2 = Analisis.objects.create(
            fk_usuario=cls.owner, fk_muestra=cls.muestra, fk_dataset=cls.dataset,
            modelo_version="v2", canal_led="BLANCO", estado="COMPLETADO",
        )
        cls.particula = Particula.objects.create(
            fk_analisis=cls.a1, area_um2="120.50", perimetro_um="35.10",
            circularidad="0.8500", convexidad="0.9000",
            clase_n1="NO_DETERMINADO", clase_n3="AZUL", clase_n4="FIBRA",
            confianza_n4="0.3400", bbox_xyxy=[10, 20, 40, 80],
            escala_um_por_pixel="0.500000", color_rgb=[11, 77, 190],
        )

    def auth(self, user):
        token = RefreshToken.for_user(user).access_token
        self.client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {token}"

    def test_pdf_real_es_descargable_paginas_y_contenido(self):
        self.auth(self.owner)
        respuesta = self.client.get(PDF, {"analisis_ids": f"{self.a1.pk},{self.a2.pk}"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertIn("attachment", respuesta["Content-Disposition"])
        self.assertIn("microplastscan-reporte-pdf-01.pdf", respuesta["Content-Disposition"])
        self.assertEqual(respuesta["Cache-Control"], "private, no-store")
        self.assertTrue(respuesta.content.startswith(b"%PDF-"))
        lector = PdfReader(io.BytesIO(respuesta.content))
        self.assertGreaterEqual(len(lector.pages), 1)
        contenido = " ".join(pagina.extract_text() for pagina in lector.pages)
        self.assertIn("microplastscan", contenido)
        self.assertIn("Reporte de detecciones", contenido)
        self.assertIn("PDF-01", contenido)
        self.assertIn("FIBRA".capitalize(), contenido)
        self.assertIn("YOLO11-seg", contenido)
        # El campo no debe inyectar código HTML ejecutable en la plantilla.
        self.assertNotIn("<script>", respuesta.content.decode("latin-1"))

    def test_html_es_una_vista_django_con_estilo_y_escape(self):
        self.auth(self.owner)
        respuesta = self.client.get(HTML, {"analisis_ids": str(self.a1.pk)})
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta["Content-Type"].startswith("text/html"))
        self.assertContains(respuesta, "<style", html=False)
        self.assertContains(respuesta, "Reporte de detecciones")
        self.assertContains(respuesta, "Moquegua &lt;script&gt;alert(1)&lt;/script&gt;", html=False)
        self.assertNotIn("<script>alert(1)</script>", respuesta.content.decode("utf-8"))
        self.assertIn("default-src 'none'", respuesta["Content-Security-Policy"])

    def test_laboratorio_diez_columnas_grupos_y_conversiones_desde_media(self):
        self.a1.nombre_archivo_original = "LB C6.png"
        self.a1.save(update_fields=["nombre_archivo_original"])
        MediaImagen.objects.create(
            fk_analisis=self.a1, tipo="ORIGINAL", nombre_original="LC C10.png",
            ruta_archivo="analisis/originales/uuid-privado.png",
        )
        MediaImagen.objects.create(
            fk_analisis=self.a1, tipo="ANOTADA", nombre_original="LD C99.png",
            ruta_archivo="analisis/segmentadas/uuid-anotada.jpg",
        )
        self.particula.bbox_xyxy = [10, 20, 41.25, 971.65]
        self.particula.segmentacion_xy = [[10, 20], [40, 20], [40, 80]]
        self.particula.save(update_fields=["bbox_xyxy", "segmentacion_xy"])
        fila = contexto_informe([self.a1])["filas"][0]
        for campo, valor in {
            "linea": "LC", "cuadrado": "C10", "cantidad": 1,
            "tipo": "FIBRA", "color": "AZUL", "altura_total_um": "475.825",
            "diametro_um": "15.625", "volumen_cm3": "—",
            "diametro_mm": "0.015625", "altura_mm": "0.475825",
        }.items():
            with self.subTest(campo=campo):
                self.assertEqual(fila[campo], valor)

        html = html_informe([self.a1])
        tabla = re.search(
            r'<table class="table lab-table" repeat="2">(.*?)</table>', html, re.S,
        ).group(1)
        grupo, encabezado, datos = re.findall(r"<tr>(.*?)</tr>", tabla, re.S)
        self.assertEqual(re.findall(r"<th[^>]*>([^<]+)</th>", grupo), [
            "Posición", "Conteo", "Morfologia",
        ])
        self.assertRegex(grupo, r'colspan="2"[^>]*>Posición</th>')
        self.assertRegex(grupo, r'colspan="7"[^>]*>Morfologia</th>')
        self.assertEqual(re.findall(r"<th[^>]*>([^<]+)</th>", encabezado), [
            "Linea", "Cuadrado", "Cantidad", "Tipo", "Color", "Altura total µm",
            "Diametro µm", "Volumen cm3", "Diametro en mm", "altura en mm",
        ])
        celdas = re.findall(r"<td[^>]*>(.*?)</td>", datos, re.S)
        self.assertEqual(len(celdas), 10)
        self.assertEqual(celdas[:3], ["LC", "C10", "1"])
        self.assertEqual(celdas[4:], [
            "AZUL", "475.825", "15.625", "—", "0.015625", "0.475825",
        ])
        self.assertEqual(celdas[3], "FIBRA")
        self.assertNotIn("#", tabla)
        self.assertNotIn("Revisar", tabla)
        registro = html.split("Registro visual", 1)[1]
        self.assertIn("IDs de partículas:", registro)
        self.assertIn(f"#{self.particula.pk}", registro)
        self.assertIn("Revisar (confianza &lt; 0,40):", registro)
        self.assertIn("Volumen cm3 queda sin determinar", html)
        self.assertNotIn("uuid-privado", html)
        self.assertLess(html.index("Detalle de detecciones"), html.index("Resumen cuantitativo"))

        self.auth(self.owner)
        respuesta = self.client.get(dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf")
        self.assertEqual(respuesta.status_code, 200)
        lector = PdfReader(io.BytesIO(respuesta.content))
        for pagina in lector.pages:
            self.assertAlmostEqual(float(pagina.mediabox.width), 841.89, delta=1)
            self.assertAlmostEqual(float(pagina.mediabox.height), 595.28, delta=1)
        texto = " ".join(pagina.extract_text() for pagina in lector.pages)
        for valor in ("Posición", "Conteo", "Morfologia", "475.825", "15.625", "0.015625", "0.475825"):
            with self.subTest(valor=valor):
                self.assertIn(valor, texto)

    def test_laboratorio_sin_nombre_ni_escala_no_infiere_cuadricula_medidas_o_volumen(self):
        self.a1.ruta_imagen_original = "analisis/originales/LC-C10-uuid-privado.png"
        self.a1.save(update_fields=["ruta_imagen_original"])
        MediaImagen.objects.create(
            fk_analisis=self.a1, tipo="ORIGINAL", nombre_original="",
            ruta_archivo=self.a1.ruta_imagen_original.name,
        )
        MediaImagen.objects.create(
            fk_analisis=self.a1, tipo="ANOTADA", nombre_original="LB C6.png",
            ruta_archivo="analisis/segmentadas/otra-uuid.jpg",
        )
        self.particula.escala_um_por_pixel = None
        self.particula.save(update_fields=["escala_um_por_pixel"])
        fila = contexto_informe([self.a1])["filas"][0]
        self.assertEqual(fila["cantidad"], 1)
        for campo in (
            "linea", "cuadrado", "altura_total_um", "diametro_um", "volumen_cm3",
            "diametro_mm", "altura_mm",
        ):
            with self.subTest(campo=campo):
                self.assertEqual(fila[campo], "—")
        html = html_informe([self.a1])
        self.assertIn("Archivo de laboratorio: No registrado", html)
        self.assertNotIn("LC-C10-uuid-privado", html)
        self.assertNotIn("analisis/originales/", html)

    def test_laboratorio_geometria_o_escala_invalida_no_producen_medidas(self):
        for caja, escala in (
            (None, "0.500000"), ([0, 0, 0, 50], "0.500000"),
            ([30, 20, 10, 50], "0.500000"), ([0, 0, 10], "0.500000"),
            ([0, 0, "NaN", 50], "0.500000"), ([0, 0, 10, 50], "0.000000"),
            ([0, 0, 10, 50], "-0.500000"), ([0, 0, 1e308, 1e308], "999999.000000"),
        ):
            with self.subTest(caja=caja, escala=escala):
                self.particula.bbox_xyxy = caja
                self.particula.escala_um_por_pixel = escala
                self.particula.save(update_fields=["bbox_xyxy", "escala_um_por_pixel"])
                fila = contexto_informe([self.a1])["filas"][0]
                for campo in ("altura_total_um", "diametro_um", "diametro_mm", "altura_mm", "volumen_cm3"):
                    self.assertEqual(fila[campo], "—")

    def test_404_para_id_ajeno_incluido_en_seleccion(self):
        self.auth(self.other)
        for params in (str(self.a1.pk), f"{self.a1.pk},{self.a2.pk}"):
            self.assertEqual(self.client.get(PDF, {"analisis_ids": params}).status_code, 404)
            self.assertEqual(self.client.get(HTML, {"analisis_ids": params}).status_code, 404)

    def test_admin_puede_descargar_analisis_de_otro_usuario(self):
        self.auth(self.admin)
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-mock") as render:
            respuesta = self.client.get(PDF, {"analisis_ids": str(self.a1.pk)})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual([a.pk for a in render.call_args.args[0]], [self.a1.pk])

    def test_sin_autenticacion_devuelve_401(self):
        for ruta in (PDF, HTML):
            self.assertEqual(self.client.get(ruta, {"analisis_ids": self.a1.pk}).status_code, 401)

    def test_ids_invalidos_y_limite(self):
        self.auth(self.owner)
        for valor in ("", "1,", ",1", "abc", "0", "-1", "2.5", "1;2", "9" * 1000):
            with self.subTest(valor=valor[:20]):
                self.assertEqual(self.client.get(PDF, {"analisis_ids": valor}).status_code, 400)
        self.assertEqual(
            self.client.get(PDF, {"analisis_ids": ",".join(map(str, range(1, 27)))}).status_code,
            400,
        )

    def test_ids_duplicados_se_renderizan_una_vez_y_con_orden_solicitado(self):
        self.auth(self.owner)
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-mock") as render:
            response = self.client.get(PDF, {"analisis_ids": f"{self.a2.pk},{self.a1.pk},{self.a1.pk}"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([a.pk for a in render.call_args.args[0]], [self.a2.pk, self.a1.pk])

    def test_no_muestra_datos_de_otra_muestra_en_un_mismo_pdf(self):
        otra = Muestra.objects.create(
            fk_usuario=self.owner, codigo="PDF-OTRA", punto_monitoreo="Arequipa",
            fecha_colecta=date(2026, 11, 10),
        )
        distinto = Analisis.objects.create(
            fk_usuario=self.owner, fk_muestra=otra,
            fk_dataset=Dataset.objects.create(
                fk_usuario=self.owner, fk_muestra=otra,
                nombre="Otro lote PDF", version="lote-pdf-02",
            ),
            modelo_version="v3", canal_led="BLANCO", estado="COMPLETADO",
        )
        self.auth(self.owner)
        respuesta = self.client.get(PDF, {"analisis_ids": f"{self.a1.pk},{distinto.pk}"})
        self.assertEqual(respuesta.status_code, 400)

    def test_imagen_privada_se_incrusta_como_miniatura_sin_url_publica(self):
        self.auth(self.owner)
        imagen = Image.new("RGB", (50, 30), color=(15, 100, 70))
        archivo = io.BytesIO()
        imagen.save(archivo, format="PNG")
        with tempfile.TemporaryDirectory() as carpeta, override_settings(MEDIA_ROOT=carpeta):
            self.a1.ruta_imagen_segmentada.save("muestra.png", ContentFile(archivo.getvalue()))
            vista = self.client.get(HTML, {"analisis_ids": str(self.a1.pk)})
            self.assertEqual(vista.status_code, 200)
            html = vista.content.decode("utf-8")
            self.assertIn("data:image/jpeg;base64,", html)
            self.assertNotIn("/private-media/", html)
            respuesta = self.client.get(PDF, {"analisis_ids": str(self.a1.pk)})
            self.assertEqual(respuesta.status_code, 200)
            self.assertGreater(len(respuesta.content), 2000)

    def test_error_del_motor_no_expone_detalles_internos(self):
        self.auth(self.owner)
        with patch("apps.api.views.generar_pdf", side_effect=RuntimeError("ruta privada /secret")):
            respuesta = self.client.get(PDF, {"analisis_ids": str(self.a1.pk)})
        self.assertEqual(respuesta.status_code, 503)
        self.assertNotIn(b"/secret", respuesta.content)

    def test_dataset_exporta_sin_parametros_los_analisis_hijos_con_accept_pdf(self):
        self.auth(self.owner)
        # Reproduce el Accept del navegador que antes provocaba HTTP 406.
        respuesta = self.client.get(
            dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf"
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertTrue(respuesta.content.startswith(b"%PDF-"))
        texto = " ".join(
            pagina.extract_text() for pagina in PdfReader(io.BytesIO(respuesta.content)).pages
        )
        self.assertIn("PDF-01", texto)
        self.assertIn("Imágenes: 2", texto)
        self.assertIn("YOLO11-seg", texto)
        self.assertIn("v2", texto)

    def test_informe_tecnico_trazabilidad_cifras_y_limites_de_medicion(self):
        self.a2.estado = "ERROR"
        self.a2.save(update_fields=["estado"])
        Particula.objects.create(
            fk_analisis=self.a1,
            area_um2="42.20", perimetro_um="20.10",
            circularidad="0.7500", convexidad="0.9000",
            clase_n1="NO_DETERMINADO", clase_n3="GRIS", clase_n4="FRAGMENTO",
            confianza_n4="0.7200", bbox_xyxy=[1, 2, 10, 15],
            escala_um_por_pixel=None, color_rgb=None,
        )
        contexto = contexto_informe([self.a1, self.a2])
        self.assertEqual(contexto["dataset_id"], self.dataset.pk)
        self.assertEqual(contexto["id_muestra"], self.muestra.pk)
        self.assertEqual(contexto["total_imagenes"], 2)
        self.assertEqual(contexto["imagenes_completadas"], 1)
        self.assertEqual(contexto["imagenes_fallidas"], 1)
        self.assertEqual(contexto["total_particulas"], 2)
        self.assertEqual(contexto["requieren_revision"], 1)
        self.assertEqual(contexto["sin_calibracion"], 1)
        self.assertEqual(contexto["total_mascaras"], 0)
        self.assertIn("YOLO11-seg", contexto["modelos"])
        self.assertIn("AZUL", contexto["canales"])
        self.assertEqual(
            {item["forma"]: item["total"] for item in contexto["distribucion"]},
            {"Fibra": 1, "Fragmento": 1},
        )
        html = html_informe([self.a1, self.a2])
        for texto in (
            "Detalle de detecciones", "Resumen cuantitativo", "Registro visual",
            "Método y alcance", "Altura total µm", "no constituye identificación química",
            "Sin escala válida: 1", "Con escala nominal no verificada: 1",
        ):
            with self.subTest(texto=texto):
                self.assertIn(texto, html)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_pdf_casillas_incluye_modelos_estados_bbox_conteos_por_imagen(self):
        self.a1.nombre_archivo_original = "LC C10.png"
        self.a1.save(update_fields=["nombre_archivo_original"])
        primera = Casilla.objects.create(
            fk_analisis=self.a1, indice=1, etiqueta="Casilla 1",
            bbox_xyxy=[10, 20, 80, 100], confianza="0.9600",
        )
        Casilla.objects.create(
            fk_analisis=self.a1, indice=2, etiqueta="Casilla 2",
            bbox_xyxy=[100, 50, 160, 130], confianza="0.7200",
        )
        tercera = Casilla.objects.create(
            fk_analisis=self.a2, indice=1, etiqueta="Casilla 1",
            bbox_xyxy=[2, 4, 25, 40], confianza="0.8800",
        )
        self.particula.fk_casilla = primera
        self.particula.save(update_fields=["fk_casilla"])
        Particula.objects.create(
            fk_analisis=self.a1, fk_casilla=primera,
            area_um2="42.00", perimetro_um="22.00",
            circularidad="0.8000", convexidad="0.9000",
            clase_n1="NO_DETERMINADO", clase_n3="AZUL", clase_n4="FIBRA",
            confianza_n4="0.8800", bbox_xyxy=[12, 22, 26, 41],
        )
        Particula.objects.create(
            fk_analisis=self.a2, fk_casilla=tercera,
            area_um2="25.00", perimetro_um="18.00",
            circularidad="0.8000", convexidad="0.9000",
            clase_n1="NO_DETERMINADO", clase_n3="GRIS", clase_n4="FRAGMENTO",
            confianza_n4="0.7400", bbox_xyxy=[4, 7, 15, 21],
        )
        self.a1.estado_casillas = "COMPLETADO"
        self.a1.modelo_casillas_version = "boxes-2026-v1"
        self.a1.save(update_fields=["estado_casillas", "modelo_casillas_version"])
        self.a2.estado_casillas = "COMPLETADO"
        self.a2.modelo_casillas_version = "boxes-2026-v2"
        self.a2.save(update_fields=["estado_casillas", "modelo_casillas_version"])

        contexto = contexto_informe([self.a1, self.a2])
        self.assertEqual(contexto["total_casillas"], 3)
        self.assertEqual(
            [imagen["contadas_en_casillas"] for imagen in contexto["imagenes"]], [2, 1],
        )
        self.assertEqual(
            [(fila["imagen"], fila["analisis_id"], fila["cantidad"]) for fila in contexto["filas_casillas"]],
            [(1, self.a1.pk, 2), (1, self.a1.pk, 0), (2, self.a2.pk, 1)],
        )
        self.assertEqual(contexto["filas_casillas"][0]["bbox"], "(10.0, 20.0) / (80.0, 100.0)")
        self.assertEqual(contexto["filas_casillas"][0]["confianza"], "0.960")
        self.assertEqual(contexto["filas_casillas"][0]["cuadrante_fisico"], "LC / C10")
        self.assertEqual(len(contexto["filas_particulas_casillas"]), 3)
        self.assertEqual(contexto["filas_particulas_casillas"][0]["casilla"], "Casilla 1")
        self.assertEqual(contexto["filas_particulas_casillas"][0]["cuadrante_fisico"], "LC / C10")
        self.assertEqual(contexto["filas_particulas_casillas"][0]["volumen_estimado"], "—")
        self.assertEqual(
            [item["modelo_casillas"] for item in contexto["imagenes"]],
            ["boxes-2026-v1", "boxes-2026-v2"],
        )
        html = html_informe([self.a1, self.a2])
        self.assertIn("Contadas", html)
        self.assertIn("Caracterización por casilla y cuadrante", html)
        self.assertIn("LC / C10", html)
        self.assertLess(html.index("Detalle de detecciones"), html.index("Casillas detectadas por imagen"))
        self.assertLess(html.index("Casillas detectadas por imagen"), html.index("Método y alcance"))
        for dato in ("boxes-2026-v1", "boxes-2026-v2", "BBox", "Partículas", "0.960", "Casilla 2"):
            self.assertIn(dato, html)

        self.auth(self.owner)
        respuesta = self.client.get(dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf")
        self.assertEqual(respuesta.status_code, 200)
        texto = " ".join(pagina.extract_text() for pagina in PdfReader(io.BytesIO(respuesta.content)).pages)
        for dato in ("Detalle de detecciones", "Casillas detectadas por imagen",
                     "boxes-2026-v1", "boxes-2026-v2", "Casilla 2", "0.960"):
            with self.subTest(dato=dato):
                self.assertIn(dato, texto)
        self.assertLess(texto.index("Detalle de detecciones"), texto.index("Casillas detectadas por imagen"))

    def test_pdf_casillas_distingue_no_configurado_y_error_sin_inventar_cajas(self):
        self.assertEqual(
            contexto_informe([self.a1])["imagenes"][0]["estado_casillas"],
            "No configurado",
        )
        self.a1.estado_casillas = "SIN_DETECCIONES"
        self.a1.modelo_casillas_version = "boxes-sin-cajas"
        self.a1.save(update_fields=["estado_casillas", "modelo_casillas_version"])
        self.a2.estado_casillas = "ERROR"
        self.a2.modelo_casillas_version = "boxes-no-disponible"
        self.a2.save(update_fields=["estado_casillas", "modelo_casillas_version"])
        contexto = contexto_informe([self.a1, self.a2])
        self.assertEqual(contexto["filas_casillas"], [])
        self.assertEqual(contexto["total_casillas"], 0)
        self.assertEqual(
            [imagen["estado_casillas"] for imagen in contexto["imagenes"]],
            ["Sin detecciones", "Error auxiliar"],
        )
        html = html_informe([self.a1, self.a2])
        self.assertIn("No se registraron casillas", html)
        self.assertIn("boxes-no-disponible", html)
        self.assertIn("boxes-sin-cajas", html)
        self.assertIn("Sin detecciones", html)
        self.assertIn("Error auxiliar", html)
        self.assertNotIn("<td><strong>Casilla 1</strong>", html)

    def test_pdf_tabla_larga_conserva_ultima_deteccion_y_repite_cabecera(self):
        for i in range(32):
            Particula.objects.create(
                fk_analisis=self.a1,
                area_um2=str(50 + i), perimetro_um="31.10",
                circularidad="0.8000", convexidad="0.9200",
                clase_n1="NO_DETERMINADO", clase_n3="GRIS", clase_n4="FIBRA",
                confianza_n4="0.8200", bbox_xyxy=[1, 2, 10, 15],
                escala_um_por_pixel="0.500000", color_rgb=[25, 70, 115],
            )
        self.auth(self.owner)
        response = self.client.get(dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf")
        self.assertEqual(response.status_code, 200)
        lector = PdfReader(io.BytesIO(response.content))
        self.assertGreaterEqual(len(lector.pages), 2)
        paginas = [p.extract_text() for p in lector.pages]
        texto = " ".join(paginas)
        ultimo = Particula.objects.filter(fk_analisis=self.a1).order_by("-pk").first()
        self.assertIn(f"#{ultimo.pk}", texto)
        paginas_detalle = [pagina for pagina in paginas if "Cantidad" in pagina]
        self.assertGreaterEqual(len(paginas_detalle), 2)
        for pagina in paginas_detalle:
            for encabezado in (
                "Posición", "Conteo", "Morfologia", "Linea", "Cuadrado", "Cantidad",
                "Tipo", "Color", "Altura total µm", "Diametro µm", "Volumen cm3",
                "Diametro en mm", "altura en mm",
            ):
                with self.subTest(encabezado=encabezado):
                    self.assertIn(encabezado, pagina)
        pagina_titulo = next(pagina for pagina in paginas if "Detalle de detecciones" in pagina)
        self.assertIn("Posición", pagina_titulo)

    def test_dataset_pdf_incluye_todas_las_imagenes_sin_listar_ids(self):
        self.auth(self.owner)
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-mock") as render:
            respuesta = self.client.get(
                dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf"
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            [item.pk for item in render.call_args.args[0]],
            [self.a1.pk, self.a2.pk],
        )

    def test_dataset_vista_html_acepta_accept_text_html_y_usa_misma_plantilla(self):
        self.auth(self.owner)
        respuesta = self.client.get(
            dataset_html(self.dataset.pk), HTTP_ACCEPT="text/html"
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta["Content-Type"].startswith("text/html"))
        self.assertContains(respuesta, "Detalle de detecciones")
        self.assertContains(respuesta, "YOLO11-seg")
        self.assertContains(respuesta, "v2")
        self.assertNotIn("analisis_ids", respuesta.content.decode("utf-8"))

    def test_dataset_investigador_ajeno_no_puede_exportar_ni_previsualizar(self):
        self.auth(self.other)
        for ruta, aceptado in (
            (dataset_pdf(self.dataset.pk), "application/pdf"),
            (dataset_html(self.dataset.pk), "text/html"),
        ):
            respuesta = self.client.get(ruta, HTTP_ACCEPT=aceptado)
            self.assertEqual(respuesta.status_code, 404)
            self.assertTrue(respuesta["Content-Type"].startswith("application/json"))

    def test_dataset_admin_si_puede_exportar_datos_de_investigador(self):
        self.auth(self.admin)
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-mock") as render:
            respuesta = self.client.get(
                dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf"
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(render.call_args.args[0]), 2)

    def test_dataset_sin_sesion_y_dataset_inexistente_devuelven_json_no_406(self):
        self.assertEqual(
            self.client.get(
                dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf"
            ).status_code,
            401,
        )
        self.auth(self.owner)
        respuesta = self.client.get(dataset_pdf(999999), HTTP_ACCEPT="application/pdf")
        self.assertEqual(respuesta.status_code, 404)
        self.assertTrue(respuesta["Content-Type"].startswith("application/json"))

    def test_dataset_sin_analisis_devuelve_409_con_accept_pdf(self):
        vacia = Muestra.objects.create(
            fk_usuario=self.owner,
            codigo="PDF-VACIA",
            punto_monitoreo="Sin imágenes",
            fecha_colecta=date(2026, 11, 10),
        )
        dataset_vacio = Dataset.objects.create(
            fk_usuario=self.owner, fk_muestra=vacia,
            nombre="Lote PDF sin imágenes", version="lote-pdf-vacio",
        )
        self.auth(self.owner)
        respuesta = self.client.get(dataset_pdf(dataset_vacio.pk), HTTP_ACCEPT="application/pdf")
        self.assertEqual(respuesta.status_code, 409)
        self.assertTrue(respuesta["Content-Type"].startswith("application/json"))

    def test_pdf_dos_datasets_de_una_misma_muestra_exportan_solo_sus_imagenes(self):
        segundo = Dataset.objects.create(
            fk_usuario=self.owner, fk_muestra=self.muestra,
            nombre="Segundo lote PDF-01", version="lote-pdf-segundo",
        )
        imagen_segunda = Analisis.objects.create(
            fk_usuario=self.owner, fk_muestra=self.muestra, fk_dataset=segundo,
            modelo_version="modelo-segundo", canal_led="BLANCO", estado="COMPLETADO",
        )
        self.auth(self.owner)
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-mock") as render:
            primero = self.client.get(dataset_pdf(self.dataset.pk), HTTP_ACCEPT="application/pdf")
            self.assertEqual(primero.status_code, 200)
            self.assertEqual(
                [fila.pk for fila in render.call_args.args[0]], [self.a1.pk, self.a2.pk],
            )
            otro = self.client.get(dataset_pdf(segundo.pk), HTTP_ACCEPT="application/pdf")
            self.assertEqual(otro.status_code, 200)
            self.assertEqual([fila.pk for fila in render.call_args.args[0]], [imagen_segunda.pk])

    def test_endpoint_anterior_tambien_corrige_accept_pdf_para_sesiones_viejas(self):
        self.auth(self.owner)
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-mock"):
            respuesta = self.client.get(
                PDF, {"analisis_ids": str(self.a1.pk)}, HTTP_ACCEPT="application/pdf"
            )
        self.assertEqual(respuesta.status_code, 200)
