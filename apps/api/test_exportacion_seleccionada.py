"""Selección de detecciones por lote: validación, aislamiento y exportaciones."""

import csv
import io
from datetime import date, datetime, timezone
from unittest.mock import patch

from pypdf import PdfReader
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Analisis, Dataset, MediaImagen, Muestra, Particula, Rol, Usuario


def endpoint(pk):
    return f"/api/v1/datasets-analisis/{pk}/exportar/"


def crear_particula(analisis, tipo="FIBRA", color="AZUL"):
    return Particula.objects.create(
        fk_analisis=analisis, clase_n1="NO_DETERMINADO", clase_n3=color,
        clase_n4=tipo, confianza_n4="0.95", area_um2="120.50",
        perimetro_um="35.10", circularidad="0.85", convexidad="0.90",
        bbox_xyxy=[10, 20, 50, 100], escala_um_por_pixel="0.500000",
    )


class ExportacionSeleccionadaTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        investigador = Rol.objects.create(nombre="INVESTIGADOR")
        administrador = Rol.objects.create(nombre="ADMINISTRADOR")
        for nombre, rol in (("dueno", investigador), ("ajeno", investigador),
                            ("admin", administrador)):
            setattr(cls, nombre, Usuario.objects.create_user(
                username=f"seleccion-{nombre}", email=f"seleccion-{nombre}@example.test",
                password="Clave2026!", nombres=nombre, apellidos="Selección", fk_rol=rol,
            ))
        cls.muestra = Muestra.objects.create(
            fk_usuario=cls.dueno, codigo="SEL-01", punto_monitoreo="Arequipa",
            fecha_colecta=date(2026, 11, 10),
        )
        cls.muestra_ajena = Muestra.objects.create(
            fk_usuario=cls.ajeno, codigo="SEL-AJENA", punto_monitoreo="Carumas",
            fecha_colecta=date(2026, 11, 11),
        )
        cls.lote = Dataset.objects.create(
            fk_usuario=cls.dueno, fk_muestra=cls.muestra,
            nombre="Selección principal", version="seleccion-1",
        )
        cls.otro_lote = Dataset.objects.create(
            fk_usuario=cls.dueno, fk_muestra=cls.muestra,
            nombre="Otro lote misma muestra", version="seleccion-2",
        )
        cls.lote_ajeno = Dataset.objects.create(
            fk_usuario=cls.ajeno, fk_muestra=cls.muestra_ajena,
            nombre="Lote de otro usuario", version="seleccion-3",
        )
        for nombre, lote, usuario, muestra, archivo in (
            ("a1", cls.lote, cls.dueno, cls.muestra, "LC C1.png"),
            ("a2", cls.lote, cls.dueno, cls.muestra, "LC C2.png"),
            ("a3", cls.lote, cls.dueno, cls.muestra, "LC C3.png"),
            ("a_otro_lote", cls.otro_lote, cls.dueno, cls.muestra, "LC C4.png"),
            ("a_ajeno", cls.lote_ajeno, cls.ajeno, cls.muestra_ajena, "LD C1.png"),
        ):
            setattr(cls, nombre, Analisis.objects.create(
                fk_dataset=lote, fk_usuario=usuario, fk_muestra=muestra,
                modelo_version="yolo-seleccion", canal_led="BLANCO", estado="COMPLETADO",
                nombre_archivo_original=archivo,
            ))
        cls.p1 = crear_particula(cls.a1)
        cls.p2 = crear_particula(cls.a1, "FRAGMENTO", "ROJO")
        cls.p3 = crear_particula(cls.a2, "PELICULA", "VERDE")
        cls.p_otro_lote = crear_particula(cls.a_otro_lote, "ESPUMA")
        cls.p_ajena = crear_particula(cls.a_ajeno)
        MediaImagen.objects.create(
            fk_analisis=cls.a1, tipo="ORIGINAL", nombre_original="LD C12.png",
            ruta_archivo="analisis/originales/seleccion-uuid.png",
        )

    def setUp(self):
        self.client.force_authenticate(user=self.dueno)

    def exportar(self, ids=None, *, formato="csv", lote=None, **kwargs):
        return self.client.post(
            endpoint((lote or self.lote).pk),
            {"formato": formato, "particula_ids": [self.p1.pk] if ids is None else ids},
            format="json", **kwargs,
        )

    def leer_csv(self, respuesta):
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "text/csv; charset=utf-8")
        contenido = b"".join(respuesta.streaming_content)
        self.assertTrue(contenido.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(contenido.count(b"\xef\xbb\xbf"), 1)
        filas = list(csv.reader(io.StringIO(contenido.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(filas[:2], [
            ["Posición", "", "Conteo", "Morfologia", "", "", "", "", "", ""],
            ["Linea", "Cuadrado", "Cantidad", "Tipo", "Color", "Altura total µm",
             "Diametro µm", "Volumen cm3", "Diametro en mm", "altura en mm"],
        ])
        self.assertTrue(all(len(fila) == 10 for fila in filas))
        return filas

    def test_csv_exporta_solo_elegidas_en_orden_estable_y_diez_columnas(self):
        respuesta = self.exportar([self.p3.pk, self.p1.pk], HTTP_ACCEPT="text/csv")
        _, cabecera, primera, segunda = self.leer_csv(respuesta)
        self.assertEqual(cabecera, [
            "Linea", "Cuadrado", "Cantidad", "Tipo", "Color", "Altura total µm",
            "Diametro µm", "Volumen cm3", "Diametro en mm", "altura en mm",
        ])
        self.assertEqual(primera, [
            "LD", "C12", "1", "FIBRA", "AZUL", "40.000", "20.000", "", "0.020000",
            "0.040000",
        ])
        self.assertEqual(segunda[0:5], ["LC", "C2", "1", "PELICULA", "VERDE"])
        self.assertEqual(respuesta["Cache-Control"], "private, no-store")
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")

    def test_csv_puede_seleccionar_una_particula_de_una_imagen(self):
        _, cabecera, fila = self.leer_csv(self.exportar([self.p2.pk]))
        self.assertEqual(len(cabecera), 10)
        self.assertEqual(fila[3:5], ["FRAGMENTO", "ROJO"])

    def test_revision_color_conserva_original_y_exporta_color_revisado(self):
        url = f"/api/v1/particulas/{self.p1.pk}/color/"
        for color in ("TRANSPARENTE", "MARRON"):
            with self.captureOnCommitCallbacks(execute=True):
                respuesta = self.client.patch(url, {"color": color}, format="json")
            self.assertEqual(respuesta.status_code, 200)
            self.p1.refresh_from_db()
            self.assertEqual(self.p1.color_automatico, "AZUL")
            self.assertEqual(self.p1.clase_n3, color)
            self.assertIsNotNone(self.p1.fecha_revision_color)
            self.assertEqual(self.p1.bbox_xyxy, [10, 20, 50, 100])
            self.assertEqual(str(self.p1.escala_um_por_pixel), "0.500000")
            self.assertEqual(self.p1.clase_n4, "FIBRA")
            self.assertFalse(self.p1.calibracion_verificada)
            filas = self.leer_csv(self.exportar([self.p1.pk]))
            self.assertEqual(filas[2][4], color)
            filas = self.leer_csv(self.client.get("/api/v1/resultados/exportar/", {"analisis": self.a1.pk}))
            self.assertEqual(filas[2][4], color)
            pdf = self.exportar([self.p1.pk], formato="pdf", HTTP_ACCEPT="application/pdf")
            self.assertEqual(pdf.status_code, 200)
            contenido = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
            self.assertIn(color, contenido)

    def test_revision_color_no_permite_mutacion_ajena_ni_payload_invalido(self):
        url = f"/api/v1/particulas/{self.p1.pk}/color/"
        for usuario, esperado in ((None, 401), (self.ajeno, 404), (self.admin, 404)):
            self.client.force_authenticate(usuario)
            self.assertEqual(self.client.patch(url, {"color": "MARRON"}, format="json").status_code, esperado)
        self.client.force_authenticate(self.dueno)
        for datos in ({"color": "INVENTADO"}, [], {"color": None}, {}):
            self.assertEqual(self.client.patch(url, datos, format="json").status_code, 400)
        self.a1.estado = "EN_PROCESO"
        self.a1.save(update_fields=["estado"])
        self.assertEqual(self.client.patch(url, {"color": "MARRON"}, format="json").status_code, 409)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.clase_n3, "AZUL")
        self.assertIsNone(self.p1.color_automatico)

    def test_csv_convierte_medidas_fraccionarias_con_seis_decimales(self):
        self.p1.bbox_xyxy = [10, 20, 41.25, 971.65]
        self.p1.save(update_fields=["bbox_xyxy"])
        for ruta, respuesta, total_filas in (
            ("POST subset", self.exportar([self.p1.pk]), 3),
            ("GET legacy", self.client.get("/api/v1/resultados/exportar/", {
                "analisis": self.a1.pk,
            }), 4),
        ):
            with self.subTest(ruta=ruta):
                filas = self.leer_csv(respuesta)
                self.assertEqual(len(filas), total_filas)
                self.assertEqual(filas[2][5:], [
                    "475.825", "15.625", "", "0.015625", "0.475825",
                ])

    def test_csv_sin_calibracion_deja_medidas_y_volumen_vacios(self):
        self.p1.escala_um_por_pixel = None
        self.p1.save(update_fields=["escala_um_por_pixel"])
        for ruta, respuesta, total_filas in (
            ("POST subset", self.exportar([self.p1.pk]), 3),
            ("GET legacy", self.client.get("/api/v1/resultados/exportar/", {
                "analisis": self.a1.pk,
            }), 4),
        ):
            with self.subTest(ruta=ruta):
                filas = self.leer_csv(respuesta)
                self.assertEqual(len(filas), total_filas)
                self.assertEqual(filas[2][5:], [""] * 5)

    def test_csv_con_todos_los_ids_coincide_con_get_legacy(self):
        seleccion = self.leer_csv(self.exportar([self.p3.pk, self.p2.pk, self.p1.pk]))
        completo = self.leer_csv(self.client.get("/api/v1/resultados/exportar/", {
            "analisis_ids": f"{self.a1.pk},{self.a2.pk},{self.a3.pk}",
        }))
        self.assertEqual(seleccion, completo)
        self.assertEqual(len(completo), 5)  # Dos cabeceras y tres partículas.

    def test_nombre_csv_incluye_lote_colecta_fecha_lima_y_seleccion(self):
        with patch("apps.api.views.timezone.now", return_value=datetime(
            2026, 11, 22, 2, 10, tzinfo=timezone.utc,
        )):
            respuesta = self.exportar([self.p1.pk, self.p3.pk], HTTP_ACCEPT="text/csv")
        self.leer_csv(respuesta)
        self.assertEqual(respuesta["Content-Disposition"],
            f'attachment; filename="microplastscan_sel-01_lote-{self.lote.pk}'
            '_colecta-2026-11-10_exportado-2026-11-21_seleccion-2.csv"')

    def test_nombre_pdf_parcial_conserva_convencion_de_reportes(self):
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-selected"):
            respuesta = self.exportar(
                [self.p1.pk, self.p3.pk], formato="pdf", HTTP_ACCEPT="application/pdf",
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Disposition"],
            f'attachment; filename="microplastscan-reporte-sel-01-dataset-{self.lote.pk}'
            '-seleccion-2.pdf"')

    def test_pdf_recibe_set_e_imagenes_elegidas_con_prefetch(self):
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-selected") as generar:
            respuesta = self.exportar(
                [self.p3.pk, self.p1.pk], formato="pdf", HTTP_ACCEPT="application/pdf",
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertEqual(respuesta.content, b"%PDF-selected")
        self.assertEqual(respuesta["Cache-Control"], "private, no-store")
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")
        generar.assert_called_once()
        analisis = generar.call_args.args[0]
        self.assertIsInstance(analisis, list)
        self.assertEqual([a.pk for a in analisis], [self.a1.pk, self.a2.pk])
        self.assertEqual(generar.call_args.kwargs, {"particula_ids": {self.p1.pk, self.p3.pk}})
        for item in analisis:
            self.assertTrue({"particulas", "casillas", "archivos_media"}.issubset(
                item._prefetched_objects_cache,
            ))

    def test_pdf_real_excluye_detecciones_e_imagenes_no_elegidas(self):
        self.p2.clase_n4 = "NO_EXPORTAR"
        self.p2.save(update_fields=["clase_n4"])
        respuesta = self.exportar([self.p1.pk], formato="pdf")
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.content.startswith(b"%PDF-"))
        texto = " ".join(pagina.extract_text() for pagina in PdfReader(
            io.BytesIO(respuesta.content),
        ).pages)
        self.assertIn("Fibra", texto)
        self.assertIn("LD C12.png", texto)
        self.assertNotIn("No exportar", texto)
        self.assertNotIn("LC C2.png", texto)
        self.assertNotIn("LC C3.png", texto)

    def test_pdf_con_todos_los_ids_usa_contrato_legacy_e_incluye_imagenes_vacias(self):
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-completo") as generar:
            respuesta = self.exportar(
                [self.p3.pk, self.p2.pk, self.p1.pk], formato="pdf",
                HTTP_ACCEPT="application/pdf",
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertEqual(respuesta["Cache-Control"], "private, no-store")
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")
        self.assertEqual(respuesta["Content-Disposition"],
            f'attachment; filename="microplastscan-reporte-sel-01-dataset-{self.lote.pk}.pdf"')
        self.assertEqual([a.pk for a in generar.call_args.args[0]],
                         [self.a1.pk, self.a2.pk, self.a3.pk])
        self.assertEqual(generar.call_args.kwargs, {})

    def test_pdf_real_con_todos_los_ids_no_se_etiqueta_como_parcial(self):
        respuesta = self.exportar(
            [self.p1.pk, self.p2.pk, self.p3.pk], formato="pdf", HTTP_ACCEPT="application/pdf",
        )
        self.assertEqual(respuesta.status_code, 200)
        texto = " ".join(pagina.extract_text() for pagina in PdfReader(
            io.BytesIO(respuesta.content),
        ).pages)
        self.assertNotIn("selección parcial", texto.lower())
        self.assertIn("Fibra", texto)
        self.assertIn("Fragmento", texto)
        self.assertIn("Pelicula", texto)
        self.assertIn("LC C3.png", texto)

    def test_post_con_jwt_y_accept_de_archivo_respeta_mime_sin_406(self):
        self.client.force_authenticate(user=None)
        token = RefreshToken.for_user(self.dueno).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        for formato, mime in (("csv", "text/csv"), ("pdf", "application/pdf")):
            with self.subTest(formato=formato), patch(
                "apps.api.views.generar_pdf", return_value=b"%PDF-selected",
            ):
                respuesta = self.exportar(formato=formato, HTTP_ACCEPT=mime)
                self.assertEqual(respuesta.status_code, 200)
                self.assertTrue(respuesta["Content-Type"].startswith(mime))
                self.assertEqual(respuesta["Cache-Control"], "private, no-store")
                if formato == "csv":
                    self.leer_csv(respuesta)

    def test_anonimo_recibe_401_para_ambos_formatos(self):
        self.client.force_authenticate(user=None)
        for formato in ("csv", "pdf"):
            with self.subTest(formato=formato):
                self.assertEqual(self.exportar(formato=formato).status_code, 401)

    def test_investigador_ajeno_y_lote_inexistente_reciben_el_mismo_404(self):
        self.client.force_authenticate(user=self.ajeno)
        for formato in ("csv", "pdf"):
            with self.subTest(formato=formato):
                ajeno = self.exportar(formato=formato)
                inexistente = self.client.post(endpoint(999999), {
                    "formato": formato, "particula_ids": [self.p1.pk],
                }, format="json")
                self.assertEqual(ajeno.status_code, 404)
                self.assertEqual(inexistente.status_code, 404)
                self.assertEqual(ajeno.data, inexistente.data)

    def test_admin_por_rol_puede_exportar_lote_de_otro_usuario(self):
        self.assertFalse(self.admin.is_staff)
        self.assertFalse(self.admin.is_superuser)
        self.client.force_authenticate(user=self.admin)
        _, _, fila = self.leer_csv(self.exportar())
        self.assertEqual(fila[3], "FIBRA")
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-admin") as generar:
            self.assertEqual(self.exportar(formato="pdf").status_code, 200)
        self.assertEqual(generar.call_args.kwargs["particula_ids"], {self.p1.pk})

    def test_superusuario_puede_exportar_lote_ajeno(self):
        self.ajeno.is_superuser = True
        self.ajeno.save(update_fields=["is_superuser"])
        self.client.force_authenticate(user=self.ajeno)
        self.assertEqual(len(self.leer_csv(self.exportar())), 3)

    def test_is_staff_no_concede_acceso_a_otro_investigador(self):
        self.ajeno.is_staff = True
        self.ajeno.save(update_fields=["is_staff"])
        self.client.force_authenticate(user=self.ajeno)
        self.assertEqual(self.exportar().status_code, 404)

    def test_un_id_no_visible_rechaza_toda_la_seleccion_con_404_generico(self):
        for formato in ("csv", "pdf"):
            respuestas = []
            for id_invalido in (self.p_otro_lote.pk, self.p_ajena.pk, 999999, 10**100):
                with self.subTest(formato=formato, id_invalido=id_invalido), patch(
                    "apps.api.views.generar_pdf",
                ) as generar:
                    respuesta = self.exportar([self.p1.pk, id_invalido], formato=formato)
                    self.assertEqual(respuesta.status_code, 404)
                    self.assertFalse(getattr(respuesta, "streaming", False))
                    self.assertNotIn("Content-Disposition", respuesta)
                    generar.assert_not_called()
                    respuestas.append(respuesta.data)
            self.assertTrue(all(datos == respuestas[0] for datos in respuestas))

    def test_admin_tampoco_puede_mezclar_lotes_de_la_misma_muestra(self):
        self.client.force_authenticate(user=self.admin)
        for formato in ("csv", "pdf"):
            with self.subTest(formato=formato):
                self.assertEqual(self.exportar(
                    [self.p1.pk, self.p_otro_lote.pk], formato=formato,
                ).status_code, 404)

    def test_analisis_con_usuario_o_muestra_inconsistentes_no_es_visible(self):
        for usuario, muestra in ((self.ajeno, self.muestra), (self.dueno, self.muestra_ajena)):
            analisis = Analisis.objects.create(
                fk_dataset=self.lote, fk_usuario=usuario, fk_muestra=muestra,
                modelo_version="test", canal_led="BLANCO", estado="COMPLETADO",
            )
            particula = crear_particula(analisis)
            for solicitante in (self.dueno, self.admin):
                with self.subTest(usuario=usuario.pk, muestra=muestra.pk,
                                  solicitante=solicitante.pk):
                    self.client.force_authenticate(user=solicitante)
                    self.assertEqual(self.exportar([particula.pk]).status_code, 404)

    def test_dataset_de_entrenamiento_sin_muestra_recibe_404(self):
        entrenamiento = Dataset.objects.create(
            fk_usuario=self.dueno, nombre="Entrenamiento", version="sel-train",
        )
        self.assertEqual(self.exportar(lote=entrenamiento).status_code, 404)

    def test_campos_obligatorios_y_objeto_json_estricto(self):
        for datos in (None, [], "texto", 7, True, {}, {"formato": "csv"},
                      {"particula_ids": [self.p1.pk]},
                      {"formato": "csv", "particula_ids": [self.p1.pk], "dataset": self.lote.pk}):
            with self.subTest(datos=datos):
                respuesta = self.client.post(endpoint(self.lote.pk), datos, format="json")
                self.assertEqual(respuesta.status_code, 400)

    def test_formato_debe_ser_csv_o_pdf_exacto(self):
        for formato in (None, "", "CSV", "laboratorio", "html", 1, True, ["csv"], {"csv": 1}):
            with self.subTest(formato=formato):
                self.assertEqual(self.exportar(formato=formato).status_code, 400)

    def test_particula_ids_debe_ser_una_lista_no_vacia_de_enteros_positivos(self):
        valores = (None, [], self.p1.pk, str(self.p1.pk), "1,2", {"id": self.p1.pk},
                   [0], [-1], [True], [False], [self.p1.pk, True], [1.0], ["1"],
                   [None], [[self.p1.pk]], [{"id": self.p1.pk}])
        for ids in valores:
            with self.subTest(ids=ids):
                respuesta = self.client.post(endpoint(self.lote.pk), {
                    "formato": "csv", "particula_ids": ids,
                }, format="json")
                self.assertEqual(respuesta.status_code, 400)

    def test_duplicados_se_rechazan_sin_exportar_parcialmente(self):
        for formato in ("csv", "pdf"):
            with self.subTest(formato=formato):
                respuesta = self.exportar([self.p1.pk, self.p1.pk], formato=formato)
                self.assertEqual(respuesta.status_code, 400)
                self.assertNotIn("Content-Disposition", respuesta)

    def test_mas_de_diez_mil_ids_recibe_400(self):
        self.assertEqual(self.exportar(list(range(1, 10002))).status_code, 400)

    def test_json_malformado_recibe_400_con_accept_csv_y_pdf(self):
        for mime in ("text/csv", "application/pdf"):
            with self.subTest(mime=mime):
                respuesta = self.client.post(
                    endpoint(self.lote.pk), '{"formato":"pdf","particula_ids":[1,}',
                    content_type="application/json", HTTP_ACCEPT=mime,
                )
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(respuesta["Content-Type"], "application/json")

    def test_formulario_no_sustituye_el_cuerpo_json(self):
        respuesta = self.client.post(endpoint(self.lote.pk), {
            "formato": "csv", "particula_ids": [self.p1.pk],
        }, format="multipart")
        self.assertEqual(respuesta.status_code, 400)

    def test_fallo_pdf_recibe_503_sin_exponer_detalle_interno(self):
        with patch("apps.api.views.generar_pdf", side_effect=RuntimeError("detalle-privado")), \
                patch("apps.api.views.logger.exception"):
            respuesta = self.exportar(formato="pdf")
        self.assertEqual(respuesta.status_code, 503)
        self.assertNotIn("detalle-privado", str(respuesta.data))
        self.assertNotIn("Content-Disposition", respuesta)

    def test_exportar_no_modifica_registros_ni_seleccion_persistida(self):
        modelos = (Muestra, Dataset, Analisis, Particula, MediaImagen)
        antes = {modelo: list(modelo.objects.order_by("pk").values()) for modelo in modelos}
        self.leer_csv(self.exportar([self.p2.pk]))
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-selected"):
            self.assertEqual(self.exportar([self.p3.pk], formato="pdf").status_code, 200)
        self.assertEqual(self.exportar([self.p1.pk, self.p_ajena.pk]).status_code, 404)
        despues = {modelo: list(modelo.objects.order_by("pk").values()) for modelo in modelos}
        self.assertEqual(antes, despues)

    def test_get_legacy_sigue_exportando_todas_las_particulas_e_imagenes(self):
        respuesta = self.client.get("/api/v1/resultados/exportar/", {
            "analisis_ids": str(self.a1.pk), "particula_ids": str(self.p1.pk),
        })
        _, _, primera, segunda = self.leer_csv(respuesta)
        self.assertEqual([primera[3], segunda[3]], ["FIBRA", "FRAGMENTO"])
        with patch("apps.api.views.generar_pdf", return_value=b"%PDF-legacy") as generar:
            respuesta = self.client.get(f"/api/v1/datasets-analisis/{self.lote.pk}/reporte/pdf/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual([a.pk for a in generar.call_args.args[0]],
                         [self.a1.pk, self.a2.pk, self.a3.pk])
        self.assertEqual(generar.call_args.kwargs, {})
        self.assertIn(f"-dataset-{self.lote.pk}.pdf", respuesta["Content-Disposition"])

    def test_nueva_ruta_solo_acepta_post(self):
        self.assertEqual(self.client.get(endpoint(self.lote.pk)).status_code, 405)
