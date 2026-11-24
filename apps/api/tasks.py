"""Procesamiento de imágenes persistente y reintentable en workers separados."""

import logging

from celery import shared_task
from django.db import close_old_connections
from django.utils import timezone

from .models import Analisis
from .services.analisis import ejecutar_analisis
from .services.datasets_analisis import invalidar_datasets_analisis
from .services.historial import invalidar_historial

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True, acks_late=True, reject_on_worker_lost=True)
def generar_media_derivada(id_analisis: int, tipo: str, huella: str):
    from .services.media_derivados import generar_derivados

    return generar_derivados(id_analisis, tipo, huella)


def _programar_media(id_analisis):
    from .services.media_derivados import programar_analisis

    try:
        programar_analisis(id_analisis)
    except Exception:
        logger.exception("No se pudo programar media derivada de análisis %s", id_analisis)


@shared_task(bind=True, acks_late=True, reject_on_worker_lost=True, max_retries=2)
def procesar_imagen(self, id_analisis: int) -> dict:
    """Ejecuta YOLO fuera de Gunicorn. La base de datos conserva el estado.

    Ante pérdida de un worker Celery reentrega. Una ejecución completada
    se detecta y no se vuelven a insertar partículas.
    """
    close_old_connections()
    try:
        analisis = Analisis.objects.get(pk=id_analisis)
        if analisis.estado == "COMPLETADO":
            _programar_media(id_analisis)
            return {"id_analisis": id_analisis, "estado": "COMPLETADO"}
        Analisis.objects.filter(pk=id_analisis).update(
            estado="EN_PROCESO",
            error_procesamiento="",
            fecha_inicio_procesamiento=timezone.now(),
            fecha_fin_procesamiento=None,
        )
        invalidar_historial(analisis.fk_usuario_id)
        invalidar_datasets_analisis(analisis.fk_usuario_id)
        analisis.refresh_from_db()
        try:
            ejecutar_analisis(analisis)
        except Exception as exc:
            logger.exception("Error procesando análisis %s", id_analisis)
            if self.request.retries < self.max_retries:
                raise self.retry(exc=exc, countdown=5 * (2 ** self.request.retries)) from exc
            Analisis.objects.filter(pk=id_analisis).update(
                estado="ERROR",
                fecha_fin_procesamiento=timezone.now(),
                error_procesamiento="La imagen no pudo procesarse después de los reintentos.",
            )
            invalidar_historial(analisis.fk_usuario_id)
            invalidar_datasets_analisis(analisis.fk_usuario_id)
            return {"id_analisis": id_analisis, "estado": "ERROR"}

        Analisis.objects.filter(pk=id_analisis).update(
            fecha_fin_procesamiento=timezone.now(),
        )
        invalidar_historial(analisis.fk_usuario_id)
        invalidar_datasets_analisis(analisis.fk_usuario_id)
        _programar_media(id_analisis)
        return {"id_analisis": id_analisis, "estado": "COMPLETADO"}
    finally:
        close_old_connections()
