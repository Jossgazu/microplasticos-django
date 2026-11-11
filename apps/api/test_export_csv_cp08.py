"""CP-08: exportación CSV reproducible, sin tocar usuarios ni datos productivos."""
import csv
import io
from datetime import date
from rest_framework import status
from .models import Analisis, Particula, Muestra, Usuario
from .tests import APIBaseTestCase

ENDPOINT = '/api/v1/resultados/exportar/'


class ExportacionCsvCP08Tests(APIBaseTestCase):
    def _analisis(self, identificador, *, owner=None):
        usuario = owner or self.usuario
        muestra = self.muestra if owner is None else Muestra.objects.create(
            fk_usuario=usuario, codigo=f'QA-CP08-{identificador}',
            punto_monitoreo='QA aislado', fecha_colecta=date(2026, 11, 10))
        return Analisis.objects.create(
            fk_muestra=muestra, fk_usuario=usuario,
            modelo_version='bestv2-qa', canal_led='BLANCO',
            ruta_imagen_original=f'analisis/originales/qa{identificador}.png',
            estado='COMPLETADO')

    def _particula(self, analisis, clase, area):
        return Particula.objects.create(
            fk_analisis=analisis, area_um2=area, perimetro_um=42,
            circularidad=0.65, convexidad=0.9,
            clase_n1='NO_DETERMINADO', clase_n3='AZUL',
            clase_n4=clase, confianza_n4=0.92)

    def _leer_csv(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response['Content-Type'].startswith('text/csv'))
        self.assertIn('attachment', response['Content-Disposition'])
        contenido = b''.join(response.streaming_content).decode('utf-8-sig')
        return list(csv.DictReader(io.StringIO(contenido), delimiter=';'))

    def test_anonimo_sin_jwt_no_puede_exportar(self):
        self.assertEqual(self.client.get(ENDPOINT).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_dos_analisis_con_tres_particulas_se_exportan_y_consolidan(self):
        self.autenticar()
        a1 = self._analisis(1)
        a2 = self._analisis(2)
        primera = self._particula(a1, 'FIBRA', 120)
        primera.color_rgb = [22, 40, 200]
        primera.fuente_color = 'MASCARA'
        primera.segmentacion_xy = [[0, 0], [10, 0], [10, 10], [0, 10]]
        primera.escala_um_por_pixel = 0.5
        primera.save(update_fields=['color_rgb', 'fuente_color', 'segmentacion_xy', 'escala_um_por_pixel'])
        self._particula(a1, 'FRAGMENTO', 50)
        self._particula(a2, 'FIBRA', 80)
        filas = self._leer_csv(self.client.get(ENDPOINT, {'analisis_ids': f'{a1.pk},{a2.pk}'}))
        self.assertEqual(len(filas), 3)
        self.assertEqual({str(a1.pk), str(a2.pk)}, {f['id_analisis'] for f in filas})
        self.assertEqual([f['clase_n4'] for f in filas], ['FIBRA', 'FRAGMENTO', 'FIBRA'])
        self.assertTrue(all(f['muestra'] == self.muestra.codigo for f in filas))
        self.assertEqual(filas[0]['modelo_version'], 'bestv2-qa')
        self.assertEqual(len(filas[0]), 26)
        self.assertEqual(filas[0]['area_um2'], '120.00')
        self.assertEqual(filas[0]['color_rgb'], '[22, 40, 200]')
        self.assertEqual(filas[0]['fuente_color'], 'MASCARA')
        self.assertEqual(filas[0]['segmentacion_xy'], '[[0, 0], [10, 0], [10, 10], [0, 10]]')
        for a in (a1, a2):
            resumen = self.client.get(f'/api/v1/analisis/{a.pk}/reporte/')
            self.assertEqual(resumen.status_code, 200)

    def test_aislamiento_horizontal_no_incluye_particulas_ajenas(self):
        otro = Usuario.objects.create_user(username='cp08otro', email='cp08otro@example.test',
                                           password='ClaveSegura2026!', nombres='Otro', apellidos='Investigador', fk_rol=self.rol)
        self._particula(self._analisis(3, owner=otro), 'FIBRA', 110)
        self.autenticar()
        filas = self._leer_csv(self.client.get(ENDPOINT))
        self.assertEqual(len(filas), 0)

    def test_filtros_invalidos_reciben_400(self):
        self.autenticar()
        self.assertEqual(self.client.get(ENDPOINT, {'analisis_ids': '1,1 OR 1=1'}).status_code, 400)
        self.assertEqual(self.client.get(ENDPOINT, {'fecha_desde': '2026-15-60'}).status_code, 400)

    def test_filtros_de_fecha_invalidos_en_listados_y_exportador_reciben_400(self):
        self.autenticar()
        for endpoint in (ENDPOINT, '/api/v1/muestras/', '/api/v1/analisis/'):
            for parametro in ('fecha_desde', 'fecha_hasta'):
                with self.subTest(endpoint=endpoint, parametro=parametro):
                    respuesta = self.client.get(endpoint, {parametro: '2026-15-60'})
                    self.assertEqual(respuesta.status_code, 400)

    def test_sin_detecciones_exporta_cabecera_sin_filas(self):
        self.autenticar()
        self._analisis(4)
        filas = self._leer_csv(self.client.get(ENDPOINT))
        self.assertEqual(filas, [])
