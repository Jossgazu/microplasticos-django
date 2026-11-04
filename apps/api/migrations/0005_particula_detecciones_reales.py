from django.db import migrations, models
from django.core.validators import MaxValueValidator, MinValueValidator


def normalizar_valores_no_inferidos(apps, schema_editor):
    Particula = apps.get_model("api", "Particula")
    Particula.objects.filter(clase_n1="PLASTICO").update(
        clase_n1="NO_DETERMINADO", confianza_n1=None
    )
    Particula.objects.filter(confianza_n3=1).update(confianza_n3=None)


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0004_usuario_groups_usuario_is_staff_usuario_is_superuser_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="particula",
            name="confianza_n1",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=5, null=True, validators=[MinValueValidator(0), MaxValueValidator(1)]),
        ),
        migrations.AlterField(
            model_name="particula",
            name="confianza_n3",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=5, null=True, validators=[MinValueValidator(0), MaxValueValidator(1)]),
        ),
        migrations.AddField(
            model_name="particula",
            name="bbox_xyxy",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.RunPython(normalizar_valores_no_inferidos, migrations.RunPython.noop),
    ]
