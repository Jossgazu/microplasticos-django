"""El administrador puede consultar informes ajenos; un investigador no."""

from datetime import date

from django.test import TestCase
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Analisis, Muestra, Particula, Rol, Usuario


class AdminReportAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        investigador = Rol.objects.create(nombre="INVESTIGADOR")
        administrador = Rol.objects.create(nombre="ADMINISTRADOR")
        cls.dueno = Usuario.objects.create_user(
            username="report-owner", email="report-owner@example.com",
            password="TestPass123!", nombres="Dueño", apellidos="Lote", fk_rol=investigador,
        )
        cls.ajeno = Usuario.objects.create_user(
            username="report-other", email="report-other@example.com",
            password="TestPass123!", nombres="Otro", apellidos="Usuario", fk_rol=investigador,
        )
        cls.admin = Usuario.objects.create_user(
            username="report-admin", email="report-admin@example.com",
            password="TestPass123!", nombres="Admin", apellidos="QA", fk_rol=administrador,
        )
        cls.muestra = Muestra.objects.create(
            fk_usuario=cls.dueno, codigo="REPORTE-ADMIN-01",
            punto_monitoreo="Carumas", fecha_colecta=date(2026, 11, 10),
        )
        cls.analisis = Analisis.objects.create(
            fk_muestra=cls.muestra, fk_usuario=cls.dueno,
            modelo_version="v-qa", canal_led="BLANCO", estado="COMPLETADO",
            ruta_imagen_original="analisis/originales/report-admin.png",
        )
        cls.particula = Particula.objects.create(
            fk_analisis=cls.analisis, area_um2="120.00", perimetro_um="50.00",
            circularidad="0.70", convexidad="0.90",
            clase_n1="NO_DETERMINADO", clase_n3="ROJO",
            clase_n4="FIBRA", confianza_n4="0.95",
            bbox_xyxy=[1, 2, 31, 42],
        )

    def autenticar(self, usuario):
        self.client.defaults["HTTP_AUTHORIZATION"] = (
            f"Bearer {RefreshToken.for_user(usuario).access_token}"
        )

    def test_admin_ve_detalle_y_reporte_de_un_investigador(self):
        self.autenticar(self.admin)
        detalle = self.client.get(f"/api/v1/analisis/{self.analisis.pk}/")
        self.assertEqual(detalle.status_code, 200)
        self.assertEqual(detalle.data["results"]["muestra"]["codigo"], "REPORTE-ADMIN-01")
        self.assertEqual(detalle.data["results"]["particulas"][0]["id_particula"], self.particula.pk)

        reporte = self.client.get(f"/api/v1/analisis/{self.analisis.pk}/reporte/")
        self.assertEqual(reporte.status_code, 200)
        self.assertEqual(reporte.data["results"]["resumen"]["total_particulas"], 1)

        csv = self.client.get(f"/api/v1/resultados/exportar/?analisis_ids={self.analisis.pk}")
        self.assertEqual(csv.status_code, 200)
        contenido = b"".join(csv.streaming_content).decode("utf-8-sig")
        self.assertIn("Linea;Cuadrado;Cantidad;Tipo;Color", contenido)
        self.assertIn(";1;FIBRA;ROJO;", contenido)

    def test_propietario_sigue_pudiendo_consultar_sus_resultados(self):
        self.autenticar(self.dueno)
        self.assertEqual(self.client.get(f"/api/v1/analisis/{self.analisis.pk}/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/v1/analisis/{self.analisis.pk}/reporte/").status_code, 200)

    def test_investigador_ajeno_no_puede_ver_ni_exportar(self):
        self.autenticar(self.ajeno)
        self.assertEqual(self.client.get(f"/api/v1/analisis/{self.analisis.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/v1/analisis/{self.analisis.pk}/reporte/").status_code, 404)
        csv = self.client.get(f"/api/v1/resultados/exportar/?analisis_ids={self.analisis.pk}")
        self.assertEqual(csv.status_code, 200)
        # Solo los dos encabezados del formato laboratorio; ninguna partícula
        # perteneciente a otro investigador puede filtrarse a la exportación.
        self.assertEqual(len(b"".join(csv.streaming_content).decode("utf-8-sig").splitlines()), 2)

    def test_no_autenticado_no_puede_ver_reportes(self):
        self.assertEqual(self.client.get(f"/api/v1/analisis/{self.analisis.pk}/").status_code, 401)
        self.assertEqual(self.client.get(f"/api/v1/analisis/{self.analisis.pk}/reporte/").status_code, 401)
