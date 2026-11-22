"""CP-08: exportación CSV reproducible, sin tocar usuarios ni datos productivos."""
import csv
import io
from datetime import date

from rest_framework import status

from .models import Analisis, Muestra, Particula, Usuario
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

    def _leer_csv(self, response, *, laboratorio=True):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response['Content-Type'].startswith('text/csv'))
        self.assertIn('attachment', response['Content-Disposition'])
        contenido = io.StringIO(b''.join(response.streaming_content).decode('utf-8-sig'))
        if laboratorio:
            self.assertEqual(next(csv.reader(contenido, delimiter=';')), [
                'Posición', '', 'Conteo', 'Morfologia', '', '', '', '', '', '',
            ])
        return list(csv.DictReader(contenido, delimiter=';'))

    def _cabecera_csv(self, response, *, laboratorio=True):
        self.assertEqual(response.status_code, 200)
        contenido = b''.join(response.streaming_content).decode('utf-8-sig')
        filas = csv.reader(io.StringIO(contenido), delimiter=';')
        if laboratorio:
            self.assertEqual(next(filas), [
                'Posición', '', 'Conteo', 'Morfologia', '', '', '', '', '', '',
            ])
        return next(filas)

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
        self.assertEqual([f['Tipo'] for f in filas], ['FIBRA', 'FRAGMENTO', 'FIBRA'])
        self.assertEqual([f['Cantidad'] for f in filas], ['1', '1', '1'])
        self.assertTrue(all(f['Color'] == 'AZUL' for f in filas))
        self.assertEqual(list(filas[0]), [
            'Linea', 'Cuadrado', 'Cantidad', 'Tipo', 'Color', 'Altura total µm',
            'Diametro µm', 'Volumen cm3', 'Diametro en mm', 'altura en mm',
        ])
        # Sin nombre original, ni bbox calibrado de esta partícula, ni
        # profundidad real: no se completan medidas por inferencia arbitraria.
        self.assertEqual(filas[0]['Linea'], '')
        self.assertEqual(filas[0]['Cuadrado'], '')
        self.assertEqual(filas[0]['Volumen cm3'], '')
        self.assertEqual(filas[0]['Diametro µm'], '')
        self.assertEqual(filas[0]['Altura total µm'], '')
        self.assertEqual(filas[0]['altura en mm'], '')

        # Los consumidores previos mantienen acceso al CSV técnico con todas
        # las columnas de trazabilidad mediante una opción explícita.
        tecnico = self._leer_csv(self.client.get(ENDPOINT, {
            'analisis_ids': f'{a1.pk},{a2.pk}', 'formato': 'tecnico',
        }), laboratorio=False)
        self.assertEqual({str(a1.pk), str(a2.pk)}, {f['id_analisis'] for f in tecnico})
        self.assertEqual(len(tecnico[0]), 29)
        self.assertEqual(tecnico[0]['color_rgb'], '[22, 40, 200]')
        self.assertEqual(tecnico[0]['area_um2'], '120.00')
        self.assertEqual(tecnico[0]['segmentacion_xy'], '[[0, 0], [10, 0], [10, 10], [0, 10]]')
        for a in (a1, a2):
            resumen = self.client.get(f'/api/v1/analisis/{a.pk}/reporte/')
            self.assertEqual(resumen.status_code, 200)

    def test_csv_laboratorio_desde_nombre_real_y_bbox_calibrado(self):
        self.autenticar()
        a1 = self._analisis(5)
        a1.nombre_archivo_original = 'LC C10.jpg'
        a1.save(update_fields=['nombre_archivo_original'])
        fibra = self._particula(a1, 'FIBRA', 120)
        fibra.bbox_xyxy = [10, 20, 50, 120]
        fibra.escala_um_por_pixel = '0.500000'
        fibra.save(update_fields=['bbox_xyxy', 'escala_um_por_pixel'])
        fila, = self._leer_csv(self.client.get(ENDPOINT, {'analisis': a1.pk}))
        self.assertEqual(fila, {
            'Linea': 'LC', 'Cuadrado': 'C10', 'Cantidad': '1', 'Tipo': 'FIBRA',
            'Color': 'AZUL', 'Altura total µm': '50.000',
            'Diametro µm': '20.000', 'Volumen cm3': '', 'Diametro en mm': '0.020000',
            'altura en mm': '0.050000',
        })

    def test_csv_no_inventa_codigo_de_imagen_por_ruta_uuid_ni_medidas_sin_escala(self):
        self.autenticar()
        a1 = self._analisis(6)
        a1.nombre_archivo_original = 'micrografia_sin_codigo.png'
        a1.save(update_fields=['nombre_archivo_original'])
        fragmento = self._particula(a1, 'FRAGMENTO', 80)
        fragmento.bbox_xyxy = [10, 20, 20, 50]
        fragmento.save(update_fields=['bbox_xyxy'])
        fila, = self._leer_csv(self.client.get(ENDPOINT, {'analisis': a1.pk}))
        self.assertEqual(fila['Linea'], '')
        self.assertEqual(fila['Cuadrado'], '')
        self.assertEqual(fila['Altura total µm'], '')
        self.assertEqual(fila['Diametro µm'], '')
        self.assertEqual(fila['Diametro en mm'], '')
        self.assertEqual(fila['altura en mm'], '')
        self.assertEqual(fila['Volumen cm3'], '')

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
        self.assertEqual(self.client.get(ENDPOINT, {'formato': 'invalido'}).status_code, 400)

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
        self.assertEqual(self._cabecera_csv(self.client.get(ENDPOINT)), [
            'Linea', 'Cuadrado', 'Cantidad', 'Tipo', 'Color', 'Altura total µm',
            'Diametro µm', 'Volumen cm3', 'Diametro en mm', 'altura en mm',
        ])
        self.assertEqual(self._cabecera_csv(self.client.get(ENDPOINT, {
            'formato': 'casillas',
        }), laboratorio=False), [
            'Linea', 'Cuadrado', 'Cantidad', 'Tipo', 'Color', 'Altura total µm',
            'Diametro µm', 'Volumen cm3', 'Diametro en mm',
            'Casilla detectada', 'Partículas en casilla',
        ])
