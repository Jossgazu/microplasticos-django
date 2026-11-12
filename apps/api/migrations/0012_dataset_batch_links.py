"""Crear las relaciones DATASETM -> MUESTRA y ANALISIS -> DATASETM.

Se conserva DATASETM.nombre/version, IMAGEN y ENTRENAMIENTO, incluso si un
dataset de entrenamiento anterior no tiene MUESTRA.  Los FK nuevos son
opcionales para soportar despliegues con escritores todavía no actualizados.

IMPORTANTE (PostgreSQL): esta migración SOLO cambia el esquema. El backfill
de datos se ejecuta después, en 0013, para evitar CREATE INDEX con eventos
pendientes de triggers FK dentro de la misma transacción.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Count


def crear_lotes_historicos(apps, schema_editor):
    """Un lote por muestra histórica; reejecutable sin duplicar registros."""
    Dataset = apps.get_model("api", "Dataset")
    Muestra = apps.get_model("api", "Muestra")
    Analisis = apps.get_model("api", "Analisis")
    alias = schema_editor.connection.alias

    # Un agregado evita cargar todas las imágenes en memoria.
    conteos = dict(
        Analisis.objects.using(alias)
        .values("fk_muestra_id")
        .annotate(total=Count("pk"))
        .values_list("fk_muestra_id", "total")
    )

    # El orden por PK y el versionado determinista facilitan la auditoría.
    muestras = Muestra.objects.using(alias).values(
        "id_muestra", "codigo", "fk_usuario_id",
    ).order_by("id_muestra")
    for muestra in muestras.iterator(chunk_size=500):
        muestra_id = muestra["id_muestra"]
        total = conteos.get(muestra_id, 0)

        # Si se ejecuta de nuevo el backfill, conservar el lote ya asociado.
        lote = (
            Dataset.objects.using(alias)
            .filter(fk_muestra_id=muestra_id)
            .order_by("id_dataset")
            .first()
        )
        if lote is None:
            nombre = f"Histórico · {muestra['codigo']}"[:80]
            base_version = f"hist-{muestra_id}"[:20]
            version = base_version
            numero = 1
            # No adoptar por accidente un DATASETM legacy sin muestra que
            # coincida con el nombre/version históricos propuestos.
            while Dataset.objects.using(alias).filter(
                nombre=nombre, version=version,
            ).exists():
                sufijo = f"-{numero}"
                version = f"{base_version[:20 - len(sufijo)]}{sufijo}"
                numero += 1

            lote = Dataset.objects.using(alias).create(
                fk_muestra_id=muestra_id,
                fk_usuario_id=muestra["fk_usuario_id"],
                nombre=nombre,
                version=version,
                descripcion="Lote recuperado de los análisis históricos de la muestra.",
                total_imagenes=total,
            )
        elif lote.version.startswith("hist-") and lote.total_imagenes != total:
            # Reejecutar la función tras tráfico antiguo actualiza su conteo,
            # sin modificar metadatos de lotes preexistentes no históricos.
            Dataset.objects.using(alias).filter(pk=lote.pk).update(
                total_imagenes=total,
            )

        # Nunca sobrescribir relaciones fk_dataset ya confirmadas.
        Analisis.objects.using(alias).filter(
            fk_muestra_id=muestra_id, fk_dataset_id__isnull=True,
        ).update(fk_dataset_id=lote.pk)


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0011_particula_segmentacion_color"),
    ]

    operations = [
        migrations.AddField(
            model_name="dataset",
            name="fk_muestra",
            field=models.ForeignKey(
                blank=True, db_column="id_muestra", null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="lotes_analisis", to="api.muestra",
            ),
        ),
        migrations.AddField(
            model_name="analisis",
            name="fk_dataset",
            field=models.ForeignKey(
                blank=True, db_column="id_dataset", null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="analisis", to="api.dataset",
            ),
        ),
    ]
