"""Reconstruye referencias a archivos existentes sin tocarlos ni renombrarlos."""

import unicodedata
from uuid import uuid4

from django.db import migrations


def _nombre_seguro(nombre):
    limpio = unicodedata.normalize('NFC', str(nombre or ''))
    limpio = limpio.replace('\\', '/').rsplit('/', 1)[-1]
    limpio = ''.join(c for c in limpio if unicodedata.category(c) != 'Cc').strip()
    return ('' if limpio in {'.', '..'} else limpio)[:255]


def poblar_media(apps, schema_editor):
    Analisis = apps.get_model('api', 'Analisis')
    MediaImagen = apps.get_model('api', 'MediaImagen')
    alias = schema_editor.connection.alias
    pendientes = []
    for analisis in Analisis.objects.using(alias).only(
        'id_analisis', 'fecha_analisis', 'nombre_archivo_original',
        'ruta_imagen_original', 'ruta_imagen_segmentada',
    ).iterator(chunk_size=1000):
        original = analisis.ruta_imagen_original.name
        anotada = analisis.ruta_imagen_segmentada.name if analisis.ruta_imagen_segmentada else ''
        for tipo, ruta, nombre in (
            ('ORIGINAL', original, _nombre_seguro(analisis.nombre_archivo_original)),
            ('ANOTADA', anotada, ''),
        ):
            if ruta:
                pendientes.append(MediaImagen(
                    id_media=uuid4(), fk_analisis_id=analisis.pk, tipo=tipo,
                    nombre_original=nombre, ruta_archivo=ruta,
                    fecha_registro=analisis.fecha_analisis,
                ))
        if len(pendientes) >= 1000:
            MediaImagen.objects.using(alias).bulk_create(
                pendientes, batch_size=500, ignore_conflicts=True,
            )
            pendientes.clear()
    if pendientes:
        MediaImagen.objects.using(alias).bulk_create(
            pendientes, batch_size=500, ignore_conflicts=True,
        )


class Migration(migrations.Migration):
    dependencies = [('api', '0016_media_imagen')]

    operations = [migrations.RunPython(poblar_media, migrations.RunPython.noop)]
