"""Limpieza de derivados sólo después de confirmar la eliminación."""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Analisis
from .services.media_derivados import limpiar_derivados, tiene_derivados


@receiver(post_delete, sender=Analisis, dispatch_uid="limpiar_media_derivados_analisis")
def limpiar_media_derivados(sender, instance, using, **kwargs):
    id_analisis = instance.pk
    # post_delete se ejecuta tras el DELETE SQL. Un generador concurrente
    # necesita el lock de esa fila antes de crear su directorio.
    if tiene_derivados(id_analisis):
        transaction.on_commit(lambda: limpiar_derivados(id_analisis), using=using)
