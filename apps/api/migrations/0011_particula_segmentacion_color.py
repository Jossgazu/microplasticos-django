from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0010_alter_analisis_ruta_imagen_original_and_more')]

    operations = [
        migrations.AddField(
            model_name='particula', name='segmentacion_xy',
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='particula', name='color_rgb',
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='particula', name='fuente_color',
            field=models.CharField(
                choices=[('MASCARA', 'Máscara'), ('CAJA', 'Caja')],
                default='CAJA', max_length=10,
            ),
        ),
        migrations.AddField(
            model_name='particula', name='escala_um_por_pixel',
            field=models.DecimalField(blank=True, decimal_places=6, max_digits=12, null=True),
        ),
    ]
