from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0005_particula_detecciones_reales"),
    ]

    operations = [
        migrations.AlterField(
            model_name="entrenamiento",
            name="fk_dataset",
            field=models.ForeignKey(
                blank=True, db_column="id_dataset", null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="entrenamientos", to="api.dataset",
            ),
        ),
        migrations.AlterField(
            model_name="entrenamiento",
            name="epocas_totales",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="entrenamiento",
            name="origen",
            field=models.CharField(
                choices=[("ENTRENADO", "Entrenado en la plataforma"), ("IMPORTADO", "Archivo importado")],
                default="ENTRENADO", max_length=12,
            ),
        ),
    ]
