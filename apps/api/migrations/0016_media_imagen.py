from uuid import uuid4

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0015_casillas_auxiliares')]

    operations = [
        migrations.CreateModel(
            name='MediaImagen',
            fields=[
                ('id_media', models.UUIDField(default=uuid4, editable=False,
                                              primary_key=True, serialize=False)),
                ('tipo', models.CharField(max_length=8,
                                         choices=[('ORIGINAL', 'Original'), ('ANOTADA', 'Anotada')])),
                ('nombre_original', models.CharField(max_length=255, blank=True, default='')),
                ('ruta_archivo', models.CharField(max_length=260)),
                ('fecha_registro', models.DateTimeField(default=django.utils.timezone.now)),
                ('fk_analisis', models.ForeignKey(
                    to='api.analisis', db_column='id_analisis', related_name='archivos_media',
                    on_delete=django.db.models.deletion.CASCADE,
                )),
            ],
            options={'db_table': 'MEDIA'},
        ),
        migrations.AddConstraint(
            model_name='mediaimagen',
            constraint=models.UniqueConstraint(
                fields=('fk_analisis', 'tipo'), name='media_tipo_por_analisis',
            ),
        ),
    ]
