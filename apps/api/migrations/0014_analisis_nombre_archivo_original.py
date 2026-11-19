from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0013_backfill_dataset_batches')]

    operations = [
        migrations.AddField(
            model_name='analisis',
            name='nombre_archivo_original',
            field=models.CharField(max_length=255, blank=True, default=''),
        ),
    ]
