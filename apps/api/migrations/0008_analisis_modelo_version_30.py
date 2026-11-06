from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0007_analisis_cola_persistente"),
    ]

    operations = [
        migrations.AlterField(
            model_name="analisis",
            name="modelo_version",
            field=models.CharField(max_length=30),
        ),
    ]
