"""Asociar las muestras e imágenes antiguas a lotes DATASETM ya creados.

Separada de 0012 para que PostgreSQL confirme los índices y las claves
foráneas antes de ejecutar INSERT/UPDATE con triggers pendientes.
"""

from importlib import import_module

from django.db import migrations

# Conservar la función histórica en la migración que originalmente la contenía;
# usar modelos históricos `apps`, nunca importar los modelos Django actuales.
crear_lotes_historicos = import_module(
    "apps.api.migrations.0012_dataset_batch_links"
).crear_lotes_historicos


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0012_dataset_batch_links"),
    ]

    operations = [
        migrations.RunPython(
            crear_lotes_historicos,
            reverse_code=migrations.RunPython.noop,
            hints={"model_name": "dataset"},
        ),
    ]
