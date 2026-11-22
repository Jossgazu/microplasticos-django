"""El catálogo MEDIA conserva identidad, nombres y acceso privado al archivo."""

import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings

from .models import Analisis, MediaImagen, nombre_original_seguro
from .tests import APIBaseTestCase, imagen_prueba


class MediaImagenTests(APIBaseTestCase):
    def setUp(self):
        super().setUp()
        self.media_temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_temporal.cleanup)
        media_override = override_settings(MEDIA_ROOT=self.media_temporal.name)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.client.force_authenticate(user=self.usuario)

    @staticmethod
    def _uuid_archivo(ruta):
        return UUID(Path(ruta).stem)

    @override_settings(ANALISIS_ASINCRONO=True)
    @patch('apps.api.views.procesar_imagen.apply_async')
    def test_upload_registra_nombre_real_y_un_archivo_uuid_sin_duplicarlo(self, publicar):
        respuesta = self.client.post(
            '/api/v1/analisis/',
            {'muestra_id': self.muestra.pk, 'imagen': imagen_prueba('LD C12.png')},
            format='multipart',
        )
        self.assertEqual(respuesta.status_code, 202, respuesta.data)
        analisis = Analisis.objects.get()
        catalogo = MediaImagen.objects.get(fk_analisis=analisis, tipo='ORIGINAL')
        self.assertIsInstance(catalogo.id_media, UUID)
        self._uuid_archivo(analisis.ruta_imagen_original.name)
        self.assertEqual(analisis.nombre_archivo_original, 'LD C12.png')
        self.assertEqual(catalogo.nombre_original, 'LD C12.png')
        self.assertEqual(catalogo.ruta_archivo, analisis.ruta_imagen_original.name)
        self.assertEqual(respuesta.data['results']['nombre_archivo_original'], 'LD C12.png')
        self.assertEqual(len(respuesta.data['results']['archivos_media']), 1)
        self.assertEqual(respuesta.data['results']['archivos_media'][0]['id_media'], str(catalogo.id_media))
        self.assertNotIn('ruta_archivo', respuesta.data['results']['archivos_media'][0])
        self.assertEqual(
            len(list(Path(self.media_temporal.name, 'analisis/originales').glob('*'))), 1,
        )
        # A diferencia de un FileField, el registro MEDIA solo guarda texto.
        primero = catalogo.id_media
        MediaImagen.registrar(analisis, 'ORIGINAL')
        self.assertEqual(MediaImagen.objects.count(), 1)
        self.assertEqual(MediaImagen.objects.get().id_media, primero)
        respuesta_privada = self.client.get(
            f'/api/v1/private-media/analisis/{analisis.pk}/original/',
        )
        try:
            self.assertEqual(respuesta_privada.status_code, 200)
            self.assertGreater(len(b''.join(respuesta_privada.streaming_content)), 0)
            # En PostgreSQL, cerrar StreamingHttpResponse emite
            # request_finished y puede cerrar la conexión de este TestCase;
            # verificar la cascada antes de cerrar la respuesta de prueba.
            analisis.delete()
            self.assertEqual(MediaImagen.objects.count(), 0)
        finally:
            respuesta_privada.close()

    @override_settings(ANALISIS_ASINCRONO=False)
    @patch('apps.api.services.analisis.servicio_casillas.analizar')
    @patch('apps.api.services.analisis.servicio_yolo.analizar')
    def test_analisis_completado_guarda_referencia_anotada_una_sola_vez(self, yolo, casillas):
        casillas.return_value = {
            'casillas': [], 'estado_casillas': 'SIN_DETECCIONES',
            'modelo_casillas_version': 'aux-qa',
        }
        yolo.return_value = {
            'detecciones': [], 'modelo_version': 'yolo-qa',
            'imagen_anotada': b'imagen-generada',
        }
        respuesta = self.client.post(
            '/api/v1/analisis/',
            {'muestra_id': self.muestra.pk, 'imagen': imagen_prueba('LC C4.png')},
            format='multipart',
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.data)
        analisis = Analisis.objects.get()
        original = MediaImagen.objects.get(fk_analisis=analisis, tipo='ORIGINAL')
        anotada = MediaImagen.objects.get(fk_analisis=analisis, tipo='ANOTADA')
        self.assertEqual(original.nombre_original, 'LC C4.png')
        self.assertEqual(anotada.nombre_original, '')
        self.assertEqual(anotada.ruta_archivo, analisis.ruta_imagen_segmentada.name)
        self._uuid_archivo(analisis.ruta_imagen_segmentada.name)
        self.assertEqual(Path(self.media_temporal.name, anotada.ruta_archivo).read_bytes(),
                         b'imagen-generada')
        MediaImagen.registrar(analisis, 'ANOTADA')
        self.assertEqual(MediaImagen.objects.filter(fk_analisis=analisis).count(), 2)
        self.assertEqual(anotada.pk, MediaImagen.objects.get(
            fk_analisis=analisis, tipo='ANOTADA').pk)
        detalle = self.client.get(f'/api/v1/analisis/{analisis.pk}/')
        self.assertEqual(detalle.status_code, 200)
        self.assertEqual({archivo['tipo'] for archivo in detalle.data['results']['archivos_media']},
                         {'ORIGINAL', 'ANOTADA'})
        self.assertNotIn('ruta_archivo', str(detalle.data))

    def test_normaliza_rutas_recibidas_y_rechaza_tipo_inesperado(self):
        self.assertEqual(nombre_original_seguro('C:\\camera\\LD C12.png'), 'LD C12.png')
        self.assertEqual(nombre_original_seguro('/tmp/LC C4.png'), 'LC C4.png')
        self.assertEqual(nombre_original_seguro('directorio/LD\n C12.png'), 'LD C12.png')
        self.assertEqual(nombre_original_seguro('../..'), '')
        analisis = Analisis.objects.create(
            fk_muestra=self.muestra, fk_usuario=self.usuario,
            modelo_version='test', canal_led='BLANCO',
            ruta_imagen_original='analisis/originales/a.png',
        )
        with self.assertRaises(ValueError):
            MediaImagen.registrar(analisis, 'OTRO')
        MediaImagen.registrar(analisis, 'ORIGINAL')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MediaImagen.objects.create(
                    fk_analisis=analisis, tipo='ORIGINAL',
                    nombre_original='duplicado.png', ruta_archivo='otro.png',
                )


class MediaBackfillMigrationTests(TransactionTestCase):
    """Verifica la migración real de datos 0015 -> 0016 -> 0017."""

    def test_migra_rutas_legacy_y_deja_nombre_desconocido_vacio(self):
        previo = ('api', '0015_casillas_auxiliares')
        schema = ('api', '0016_media_imagen')
        final = ('api', '0017_media_backfill')
        try:
            executor = MigrationExecutor(connection)
            executor.migrate([previo])
            apps_previas = executor.loader.project_state([previo]).apps
            Rol = apps_previas.get_model('api', 'Rol')
            Usuario = apps_previas.get_model('api', 'Usuario')
            Muestra = apps_previas.get_model('api', 'Muestra')
            OldAnalisis = apps_previas.get_model('api', 'Analisis')
            rol = Rol.objects.create(nombre='INVESTIGADOR')
            usuario = Usuario.objects.create(
                fk_rol_id=rol.pk, username='migracion-media',
                email='migracion-media@example.invalid', password='hash',
                nombres='Prueba', apellidos='Migración',
            )
            muestra = Muestra.objects.create(
                fk_usuario_id=usuario.pk, codigo='MEDIA-MIG-01',
                punto_monitoreo='Laboratorio', fecha_colecta=date(2026, 11, 20),
            )
            conocido = OldAnalisis.objects.create(
                fk_muestra_id=muestra.pk, fk_usuario_id=usuario.pk,
                modelo_version='v1', canal_led='BLANCO',
                nombre_archivo_original='directorio/LD C12.png',
                ruta_imagen_original='analisis/originales/uuid-original.png',
                ruta_imagen_segmentada='analisis/segmentadas/uuid-anotada.jpg',
            )
            desconocido = OldAnalisis.objects.create(
                fk_muestra_id=muestra.pk, fk_usuario_id=usuario.pk,
                modelo_version='v1', canal_led='BLANCO',
                nombre_archivo_original='',
                ruta_imagen_original='analisis/originales/solo-uuid.png',
            )
            executor = MigrationExecutor(connection)
            executor.migrate([schema])
            MediaSchema = executor.loader.project_state([schema]).apps.get_model(
                'api', 'MediaImagen',
            )
            self.assertEqual(MediaSchema.objects.count(), 0)
            executor = MigrationExecutor(connection)
            executor.migrate([final])
            apps_finales = executor.loader.project_state([final]).apps
            NewAnalisis = apps_finales.get_model('api', 'Analisis')
            Media = apps_finales.get_model('api', 'MediaImagen')
            self.assertEqual(Media.objects.count(), 3)
            original = Media.objects.get(fk_analisis_id=conocido.pk, tipo='ORIGINAL')
            self.assertEqual(original.nombre_original, 'LD C12.png')
            self.assertEqual(original.ruta_archivo, 'analisis/originales/uuid-original.png')
            self.assertEqual(original.fecha_registro,
                             NewAnalisis.objects.get(pk=conocido.pk).fecha_analisis)
            self.assertIsInstance(original.pk, UUID)
            self.assertEqual(Media.objects.get(fk_analisis_id=conocido.pk,
                                               tipo='ANOTADA').nombre_original, '')
            self.assertEqual(Media.objects.get(fk_analisis_id=desconocido.pk,
                                               tipo='ORIGINAL').nombre_original, '')
            self.assertEqual(NewAnalisis.objects.get(pk=desconocido.pk)
                             .ruta_imagen_original.name, 'analisis/originales/solo-uuid.png')
        finally:
            # La suite posterior siempre arranca con el esquema vigente.
            MigrationExecutor(connection).migrate([final])
