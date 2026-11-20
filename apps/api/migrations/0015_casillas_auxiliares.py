from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('api', '0014_analisis_nombre_archivo_original')]

    operations = [
        migrations.AddField(
            model_name='analisis',
            name='estado_casillas',
            field=models.CharField(
                max_length=20, default='NO_CONFIGURADO',
                choices=[
                    ('NO_CONFIGURADO', 'Sin modelo auxiliar'),
                    ('COMPLETADO', 'Casillas detectadas'),
                    ('SIN_DETECCIONES', 'Sin casillas detectadas'),
                    ('ERROR', 'Error del modelo auxiliar'),
                ],
            ),
        ),
        migrations.AddField(
            model_name='analisis',
            name='modelo_casillas_version',
            field=models.CharField(max_length=30, blank=True, default=''),
        ),
        migrations.CreateModel(
            name='Casilla',
            fields=[
                ('id_casilla', models.AutoField(primary_key=True, serialize=False)),
                ('indice', models.PositiveIntegerField()),
                ('etiqueta', models.CharField(max_length=80)),
                ('bbox_xyxy', models.JSONField()),
                ('confianza', models.DecimalField(
                    max_digits=5, decimal_places=4,
                    validators=[MinValueValidator(0), MaxValueValidator(1)],
                )),
                ('fk_analisis', models.ForeignKey(
                    to='api.analisis', db_column='id_analisis',
                    related_name='casillas', on_delete=django.db.models.deletion.CASCADE,
                )),
            ],
            options={'db_table': 'CASILLA', 'ordering': ('indice',)},
        ),
        migrations.AddField(
            model_name='particula',
            name='fk_casilla',
            field=models.ForeignKey(
                to='api.casilla', db_column='id_casilla',
                related_name='particulas', null=True, blank=True,
                on_delete=django.db.models.deletion.SET_NULL,
            ),
        ),
        migrations.AddConstraint(
            model_name='casilla',
            constraint=models.UniqueConstraint(
                fields=('fk_analisis', 'indice'), name='casilla_indice_por_analisis',
            ),
        ),
    ]
