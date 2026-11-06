from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0006_modelos_importados"),
    ]

    operations = [
        migrations.AddField(
            model_name="analisis", name="error_procesamiento",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="analisis", name="fecha_inicio_procesamiento",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="analisis", name="fecha_fin_procesamiento",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
