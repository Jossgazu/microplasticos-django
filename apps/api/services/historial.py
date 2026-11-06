"""Caché corto de historial; nunca sustituye a la base relacional."""

import hashlib
import logging
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


def invalidar_historial(id_usuario: int) -> None:
    if settings.HISTORIAL_CACHE_SEGUNDOS <= 0:
        return
    try:
        cache.set(f"historial:revision:{id_usuario}", uuid4().hex, timeout=None)
    except Exception:
        logger.warning("No se pudo invalidar el caché de historial", exc_info=True)


def historial_en_cache(id_usuario: int, request, calcular):
    """Cachea solo listas moderadas, separadas por usuario, dominio y filtros."""
    if settings.HISTORIAL_CACHE_SEGUNDOS <= 0:
        return calcular()
    try:
        revision = cache.get(f"historial:revision:{id_usuario}", "v1")
        token = (
            f"{id_usuario}:{revision}:{request.get_host()}:"
            f"{request.query_params.urlencode()}"
        )
        clave = f"historial:datos:{hashlib.sha256(token.encode()).hexdigest()}"
        anterior = cache.get(clave)
        if anterior is not None:
            return anterior
    except Exception:
        logger.warning("Sin caché de historial; usando base relacional", exc_info=True)
        return calcular()
    data = calcular()
    if len(data) <= 200:
        try:
            cache.set(clave, data, timeout=settings.HISTORIAL_CACHE_SEGUNDOS)
        except Exception:
            logger.warning("No se pudo guardar el caché de historial", exc_info=True)
    return data
