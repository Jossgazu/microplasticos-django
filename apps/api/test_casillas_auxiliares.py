"""Pruebas aisladas del detector de casillas y su integración transaccional."""

import hashlib
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings
from PIL import Image

from .models import Analisis, Casilla, Particula
from .services.analisis import ejecutar_analisis
from .services.casillas import (
    ModeloCasillasNoDisponibleError,
    ServicioCasillas,
    indice_casilla_particula,
)
from .services.reportes_pdf import contexto_informe
from .tests import APIBaseTestCase


class _Tensor:
    def __init__(self, values):
        self.values = values

    def detach(self):
        return self

    def cpu(self):
        return self

    def tolist(self):
        return self.values


class _Cajas:
    def __init__(self, cajas, confianzas):
        self.xyxy = _Tensor(cajas)
        self.conf = _Tensor(confianzas)
        self.longitud = len(cajas)

    def __len__(self):
        return self.longitud


class ServicioCasillasTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.imagen = Path(self.tmp.name) / 'imagen.png'
        Image.new('RGB', (100, 80), (25, 25, 25)).save(self.imagen)
        self.checkpoint = Path(self.tmp.name) / 'bestboxes.pt'
        self.checkpoint.write_bytes(b'checkpoint falso para prueba de SHA')
        self.sha = hashlib.sha256(self.checkpoint.read_bytes()).hexdigest()
        self.servicio = ServicioCasillas()

    @override_settings(BOXES_MODEL_ENABLED=False)
    def test_desactivado_no_intenta_deserializar(self):
        with patch('ultralytics.YOLO') as constructor:
            salida = self.servicio.analizar(self.imagen)
        self.assertEqual(salida['estado_casillas'], 'NO_CONFIGURADO')
        self.assertEqual(salida['casillas'], [])
        constructor.assert_not_called()

    @override_settings(BOXES_MODEL_ENABLED=True, BOXES_MODEL_TRUSTED=False)
    def test_sin_autorizacion_explicita_no_deserializa(self):
        with patch('ultralytics.YOLO') as constructor:
            with self.assertRaisesRegex(ModeloCasillasNoDisponibleError, 'autorización'):
                self.servicio.analizar(self.imagen)
        constructor.assert_not_called()

    @override_settings(BOXES_MODEL_ENABLED=True, BOXES_MODEL_TRUSTED=True)
    def test_sha_incorrecta_o_checkpoint_inexistente_bloquea_carga(self):
        with override_settings(
            BOXES_MODEL_PATH=str(self.checkpoint),
            BOXES_MODEL_SHA256='0' * 64,
        ), patch('ultralytics.YOLO') as constructor:
            with self.assertRaisesRegex(ModeloCasillasNoDisponibleError, 'SHA-256'):
                self.servicio.analizar(self.imagen)
            constructor.assert_not_called()
        with override_settings(
            BOXES_MODEL_PATH=str(self.checkpoint.with_name('inexistente.pt')),
            BOXES_MODEL_SHA256=self.sha,
        ), patch('ultralytics.YOLO') as constructor:
            with self.assertRaisesRegex(ModeloCasillasNoDisponibleError, 'No se encontró'):
                self.servicio.analizar(self.imagen)
            constructor.assert_not_called()

    @override_settings(
        BOXES_MODEL_ENABLED=True,
        BOXES_MODEL_TRUSTED=True,
        BOXES_MODEL_VERSION='boxes-2026',
        BOXES_MODEL_CONFIDENCE=0.4,
        BOXES_MODEL_IMAGE_SIZE=512,
        BOXES_MODEL_DEVICE='cpu',
    )
    def test_modelo_fijo_con_sha_valida_detecciones_ordenadas_y_cache(self):
        modelo = Mock()
        modelo.task = 'detect'
        modelo.names = {0: 'casilla'}
        modelo.predict.return_value = [SimpleNamespace(boxes=_Cajas(
            [[50, 30, 90, 70], [2, 2, 40, 20], [200, 0, 300, 10], [5, 5, 5, 8]],
            [0.7, 0.9, 0.9, 0.5],
        ))]
        with override_settings(
            BOXES_MODEL_PATH=str(self.checkpoint),
            BOXES_MODEL_SHA256=self.sha,
        ), patch('ultralytics.YOLO', return_value=modelo) as constructor:
            primero = self.servicio.analizar(self.imagen)
            segundo = self.servicio.analizar(self.imagen)

        constructor.assert_called_once_with(str(self.checkpoint))
        self.assertEqual(primero, segundo)
        self.assertEqual(primero['estado_casillas'], 'COMPLETADO')
        self.assertEqual(primero['modelo_casillas_version'], 'boxes-2026')
        self.assertEqual(len(primero['casillas']), 2)
        self.assertEqual(primero['casillas'][0], {
            'bbox_xyxy': [2.0, 2.0, 40.0, 20.0],
            'confianza': 0.9, 'indice': 1, 'etiqueta': 'Casilla 1',
        })
        self.assertEqual(modelo.predict.call_args.kwargs['conf'], 0.4)
        self.assertEqual(modelo.predict.call_args.kwargs['imgsz'], 512)
        self.assertEqual(modelo.predict.call_count, 2)

    @override_settings(BOXES_MODEL_ENABLED=True, BOXES_MODEL_TRUSTED=True)
    def test_no_acepta_checkpoint_de_microplasticos_como_detector_de_casillas(self):
        falso = SimpleNamespace(task='detect', names={0: 'fibra', 1: 'fragmento'})
        with override_settings(
            BOXES_MODEL_PATH=str(self.checkpoint),
            BOXES_MODEL_SHA256=self.sha,
        ), patch('ultralytics.YOLO', return_value=falso):
            with self.assertRaises(ModeloCasillasNoDisponibleError) as rechazo:
                self.servicio.analizar(self.imagen)
        self.assertIn('únicamente la clase casilla', str(rechazo.exception.__cause__))

    def test_asociacion_es_estable_con_solapamientos_y_cajas_fuera(self):
        cajas = [
            {'indice': 1, 'bbox_xyxy': [0, 0, 50, 50], 'confianza': 0.95},
            {'indice': 2, 'bbox_xyxy': [10, 10, 30, 30], 'confianza': 0.8},
            {'indice': 3, 'bbox_xyxy': [10, 10, 30, 30], 'confianza': 0.9},
        ]
        self.assertEqual(indice_casilla_particula([15, 15, 25, 25], cajas), 3)
        self.assertEqual(indice_casilla_particula([35, 35, 45, 45], cajas), 1)
        self.assertEqual(indice_casilla_particula([45, 20, 55, 30], cajas), 1)
        self.assertIsNone(indice_casilla_particula([60, 60, 70, 70], cajas))
        self.assertIsNone(indice_casilla_particula(None, cajas))

    def test_umbral_mitad_del_cuerpo_bbox_con_centro_dentro_o_fuera(self):
        cajas = [
            {'indice': 1, 'bbox_xyxy': [0, 0, 50, 50], 'confianza': 0.9},
        ]
        # Mitad exacta se contabiliza aunque el centro esté sobre el borde.
        self.assertEqual(indice_casilla_particula([40, 10, 60, 30], cajas), 1)
        # 9 de 20 unidades de ancho: 45 % dentro; se excluye de la casilla.
        self.assertIsNone(indice_casilla_particula([41, 10, 61, 30], cajas))
        # El centro cae en el borde (50, 50), pero sólo el 25 % del bbox entra.
        self.assertIsNone(indice_casilla_particula([0, 40, 100, 60], cajas))
        self.assertEqual(indice_casilla_particula([10, 10, 25, 25], cajas), 1)

    def test_umbral_mitad_del_cuerpo_usa_mascara_en_lugar_de_bbox(self):
        cajas = [{'indice': 1, 'bbox_xyxy': [0, 0, 50, 100], 'confianza': 0.9}]
        bbox = [0, 0, 100, 100]  # Bbox tiene 50 % dentro.
        # Con máscara, el cuerpo real está TOTALMENTE fuera: no cuenta.
        mascara_fuera = [[60, 10], [90, 10], [90, 90], [60, 90]]
        self.assertIsNone(indice_casilla_particula(bbox, cajas, mascara_fuera))
        # Con máscara, el cuerpo real queda totalmente dentro: sí cuenta.
        mascara_dentro = [[10, 10], [40, 10], [40, 90], [10, 90]]
        self.assertEqual(indice_casilla_particula(bbox, cajas, mascara_dentro), 1)
        # Precisamente 50 % de la máscara cae dentro y se cuenta.
        mascara_mitad = [[40, 10], [60, 10], [60, 30], [40, 30]]
        self.assertEqual(indice_casilla_particula(bbox, cajas, mascara_mitad), 1)
        # 45 % de la máscara entra: no cuenta pese a que el bbox sí.
        mascara_menos = [[41, 10], [61, 10], [61, 30], [41, 30]]
        self.assertIsNone(indice_casilla_particula(bbox, cajas, mascara_menos))

    def test_en_varias_casillas_solo_compite_la_que_contiene_al_menos_mitad(self):
        cajas = [
            {'indice': 1, 'bbox_xyxy': [0, 0, 30, 100], 'confianza': 0.99},
            {'indice': 2, 'bbox_xyxy': [20, 0, 100, 100], 'confianza': 0.7},
        ]
        # El bbox [10,90] tiene 25 % dentro de casilla 1, 87.5 % dentro de 2.
        self.assertEqual(indice_casilla_particula([10, 10, 90, 20], cajas), 2)
        # Dos casillas con mitades exactas: desempate estable por área/confianza.
        otras = [
            {'indice': 5, 'bbox_xyxy': [0, 0, 50, 100], 'confianza': 0.85},
            {'indice': 3, 'bbox_xyxy': [50, 0, 100, 100], 'confianza': 0.95},
        ]
        self.assertEqual(indice_casilla_particula([0, 0, 100, 100], otras), 3)

    def test_contorno_invalido_usa_bbox_y_no_admite_casillas_corruptas(self):
        cajas = [
            {'indice': 1, 'bbox_xyxy': [0, 0, 50, 50], 'confianza': 0.95},
            {'indice': 2, 'bbox_xyxy': [float('nan'), 0, 10, 10], 'confianza': 0.8},
        ]
        self.assertEqual(indice_casilla_particula(
            [20, 20, 40, 40], cajas, [[float('nan'), 10], [20, 20], [40, 40]],
        ), 1)
        self.assertIsNone(indice_casilla_particula([60, 60, 70, 70], cajas))


class IntegracionCasillasTests(APIBaseTestCase):
    def _analisis(self):
        analisis = Analisis.objects.create(
            fk_usuario=self.usuario,
            fk_muestra=self.muestra,
            modelo_version='pendiente',
            canal_led='BLANCO',
            ruta_imagen_original='',
            estado='EN_PROCESO',
        )
        contenido = ContentFile(b'imagen sintetica de test')
        analisis.ruta_imagen_original.save('falsa.png', contenido, save=True)
        return analisis

    @staticmethod
    def _principal():
        def deteccion(bbox):
            return {
                'bbox_xyxy': bbox, 'area_um2': 40, 'perimetro_um': 26,
                'circularidad': 0.6, 'convexidad': 1,
                'color': 'AZUL', 'clase': 'fibra', 'confianza': 0.9,
            }
        return {
            'detecciones': [
                deteccion([10, 10, 20, 20]),
                deteccion([22, 22, 30, 30]),
                deteccion([50, 50, 60, 60]),
                deteccion([90, 90, 100, 100]),
            ],
            'imagen_anotada': b'jpeg sintetico de test',
            'modelo_version': 'microplasticos-v2',
        }

    @staticmethod
    def _auxiliar():
        return {
            'casillas': [
                {'indice': 1, 'etiqueta': 'Casilla 1',
                 'bbox_xyxy': [0, 0, 40, 40], 'confianza': 0.98},
                {'indice': 2, 'etiqueta': 'Casilla 2',
                 'bbox_xyxy': [45, 45, 80, 80], 'confianza': 0.87},
            ],
            'estado_casillas': 'COMPLETADO',
            'modelo_casillas_version': 'bestboxes-v1',
        }

    def test_inferencia_secuencial_persistencia_api_csv_y_redelivery(self):
        self.client.force_authenticate(user=self.usuario)
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            analisis = self._analisis()
            ejecucion = []
            def principal(_ruta):
                ejecucion.append('microplasticos')
                return self._principal()
            def auxiliar(_ruta):
                ejecucion.append('casillas')
                return self._auxiliar()
            with patch('apps.api.services.analisis.servicio_yolo.analizar', side_effect=principal) as uno, patch(
                'apps.api.services.analisis.servicio_casillas.analizar', side_effect=auxiliar,
            ) as dos:
                ejecutar_analisis(analisis)
                analisis.refresh_from_db()
                ejecutar_analisis(analisis)
                uno.assert_called_once()
                dos.assert_called_once()
            self.assertEqual(ejecucion, ['microplasticos', 'casillas'])

            analisis.refresh_from_db()
            self.assertEqual(analisis.estado, 'COMPLETADO')
            self.assertEqual(analisis.estado_casillas, 'COMPLETADO')
            self.assertEqual(analisis.modelo_casillas_version, 'bestboxes-v1')
            self.assertEqual(Casilla.objects.filter(fk_analisis=analisis).count(), 2)
            self.assertEqual(Particula.objects.filter(fk_analisis=analisis).count(), 4)
            particulas = list(analisis.particulas.order_by('id_particula'))
            self.assertEqual(
                [p.fk_casilla.indice if p.fk_casilla_id else None for p in particulas],
                [1, 1, 2, None],
            )

            api = self.client.get(f'/api/v1/analisis/{analisis.pk}/')
            self.assertEqual(api.status_code, 200)
            detalle = api.data['results']
            self.assertEqual(detalle['estado_casillas'], 'COMPLETADO')
            self.assertEqual(detalle['modelo_casillas_version'], 'bestboxes-v1')
            self.assertEqual(len(detalle['casillas']), 2)
            self.assertEqual(detalle['casillas'][0]['cantidad_particulas'], 2)
            self.assertEqual(
                [p['id_casilla'] for p in detalle['particulas']],
                [p.fk_casilla_id for p in particulas],
            )

            import csv
            import io
            respuesta = self.client.get('/api/v1/resultados/exportar/', {
                'analisis': analisis.pk, 'formato': 'casillas',
            })
            filas = list(csv.DictReader(
                io.StringIO(b''.join(respuesta.streaming_content).decode('utf-8-sig')),
                delimiter=';',
            ))
            self.assertEqual(
                [f['Casilla detectada'] for f in filas],
                ['Casilla 1', 'Casilla 1', 'Casilla 2', ''],
            )
            self.assertEqual(
                [f['Partículas en casilla'] for f in filas], ['2', '2', '1', ''],
            )
            self.assertEqual([f['Cantidad'] for f in filas], ['1', '1', '1', '0'])

    def test_excluye_de_conteo_por_casilla_particulas_con_mas_de_mitad_fuera(self):
        self.client.force_authenticate(user=self.usuario)
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            analisis = self._analisis()
            resultado = self._principal()
            # 30 % dentro de casilla 1; el centro queda fuera.
            parcial = dict(resultado['detecciones'][0], bbox_xyxy=[28, 5, 68, 15])
            # Caja delimitadora 50 % dentro, pero máscara sólo 20 % dentro.
            mascara = dict(resultado['detecciones'][0], bbox_xyxy=[0, 0, 80, 80],
                           segmentacion_xy=[[36, 10], [56, 10], [56, 20], [36, 20]])
            resultado['detecciones'].extend([parcial, mascara])
            with patch('apps.api.services.analisis.servicio_yolo.analizar', return_value=resultado), patch(
                'apps.api.services.analisis.servicio_casillas.analizar', return_value=self._auxiliar(),
            ):
                ejecutar_analisis(analisis)
            analisis.refresh_from_db()
            self.assertEqual(analisis.estado, 'COMPLETADO')
            self.assertEqual(analisis.particulas.count(), 6)  # Se conserva trazabilidad global.
            self.assertEqual(analisis.particulas.filter(fk_casilla__isnull=True).count(), 3)
            self.assertEqual(analisis.casillas.get(indice=1).particulas.count(), 2)
            self.assertEqual(analisis.casillas.get(indice=2).particulas.count(), 1)

            detalle = self.client.get(f'/api/v1/analisis/{analisis.pk}/').data['results']
            self.assertEqual([c['cantidad_particulas'] for c in detalle['casillas']], [2, 1])
            self.assertEqual([p['id_casilla'] for p in detalle['particulas']][-2:], [None, None])
            import csv
            import io
            respuesta = self.client.get('/api/v1/resultados/exportar/', {
                'analisis': analisis.pk, 'formato': 'casillas',
            })
            filas = list(csv.DictReader(
                io.StringIO(b''.join(respuesta.streaming_content).decode('utf-8-sig')),
                delimiter=';',
            ))
            self.assertEqual([fila['Cantidad'] for fila in filas], ['1', '1', '1', '0', '0', '0'])

    def test_reporte_historico_revalida_sin_alterar_las_particulas_guardadas(self):
        """Una asociación persistida con el criterio antiguo no debe contar."""
        import csv
        import io

        self.client.force_authenticate(user=self.usuario)
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            analisis = self._analisis()
            resultado = self._principal()
            resultado['detecciones'] = [
                dict(resultado['detecciones'][0], bbox_xyxy=[10, 10, 20, 20]),
                dict(resultado['detecciones'][1], bbox_xyxy=[35, 10, 55, 20]),
            ]
            with patch('apps.api.services.analisis.servicio_yolo.analizar', return_value=resultado), patch(
                'apps.api.services.analisis.servicio_casillas.analizar', return_value=self._auxiliar(),
            ):
                ejecutar_analisis(analisis)
            casilla = analisis.casillas.get(indice=1)
            fuera = analisis.particulas.order_by('id_particula').last()
            self.assertIsNone(fuera.fk_casilla_id)
            # Simula análisis completado antes de activar la nueva regla:
            # el algoritmo antiguo asociaba también el solape inferior a 50 %.
            fuera.fk_casilla = casilla
            fuera.save(update_fields=['fk_casilla'])

            respuesta = self.client.get(f'/api/v1/analisis/{analisis.pk}/')
            self.assertEqual(respuesta.status_code, 200)
            detalle = respuesta.data['results']
            self.assertEqual(detalle['total_particulas'], 2)  # Total YOLO intacto.
            self.assertEqual(detalle['casillas'][0]['cantidad_particulas'], 1)
            self.assertEqual([p['id_casilla'] for p in detalle['particulas']], [casilla.pk, None])

            for formato, cantidades, casillas_esperadas in (
                ('casillas', ['1', '0'], ['Casilla 1', '']),
                ('laboratorio', ['1', '1'], None),
            ):
                exportado = self.client.get('/api/v1/resultados/exportar/', {
                    'analisis': analisis.pk, 'formato': formato,
                })
                contenido = io.StringIO(
                    b''.join(exportado.streaming_content).decode('utf-8-sig'),
                )
                if formato == 'laboratorio':
                    self.assertEqual(next(csv.reader(contenido, delimiter=';')), [
                        'Posición', '', 'Conteo', 'Morfologia', '', '', '', '', '', '',
                    ])
                filas = list(csv.DictReader(contenido, delimiter=';'))
                self.assertEqual([fila['Cantidad'] for fila in filas], cantidades)
                if casillas_esperadas is not None:
                    self.assertEqual(
                        [fila['Casilla detectada'] for fila in filas], casillas_esperadas,
                    )
                    self.assertEqual([fila['Partículas en casilla'] for fila in filas], ['1', ''])

            contexto = contexto_informe([analisis])
            self.assertEqual(contexto['filas_casillas'][0]['cantidad'], 1)
            # Es una corrección de consulta, no una modificación de datos ni
            # el reprocesamiento de imágenes originales en producción.
            fuera.refresh_from_db()
            self.assertEqual(fuera.fk_casilla_id, casilla.pk)

    @override_settings(BOXES_MODEL_ENABLED=True, BOXES_MODEL_VERSION='aux-v1')
    def test_error_auxiliar_conserva_todas_las_particulas_y_reporta_estado(self):
        with tempfile.TemporaryDirectory() as medio, override_settings(MEDIA_ROOT=medio):
            analisis = self._analisis()
            with patch('apps.api.services.analisis.servicio_yolo.analizar', return_value=self._principal()), patch(
                'apps.api.services.analisis.servicio_casillas.analizar',
                side_effect=RuntimeError('checkpoint ausente'),
            ):
                ejecutar_analisis(analisis)
            analisis.refresh_from_db()
            self.assertEqual(analisis.estado, 'COMPLETADO')
            self.assertEqual(analisis.estado_casillas, 'ERROR')
            self.assertEqual(analisis.modelo_casillas_version, 'aux-v1')
            self.assertEqual(analisis.particulas.count(), 4)
            self.assertEqual(analisis.casillas.count(), 0)
            self.assertFalse(analisis.particulas.exclude(fk_casilla=None).exists())
