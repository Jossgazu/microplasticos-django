"""Consultas ligeras y caché del historial agrupado por lotes DATASETM.

Muestra almacena la recolección ambiental; cada Dataset es un lote independiente
de esa muestra y cada Analisis es una imagen procesada dentro del lote.
"""

import hashlib
import logging
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Case, CharField, Count, F, Max, OuterRef, Q, Subquery, Value, When
from django.shortcuts import get_object_or_404
from django.urls import reverse

from ..models import Analisis, Dataset, Entrenamiento, Imagen, Muestra, Particula
from .historial import invalidar_historial

logger = logging.getLogger(__name__)

ESTADOS_DATASET = {"SIN_IMAGENES", "EN_COLA", "EN_PROCESO", "COMPLETADO", "ERROR", "PARCIAL"}


def _segundos_cache():
    return getattr(settings, "DATASETS_ANALISIS_CACHE_SEGUNDOS", 20)


def invalidar_datasets_analisis(id_usuario: int) -> None:
    """Una mutación de cualquier imagen invalida la vista propia y la global."""
    if _segundos_cache() <= 0:
        return
    try:
        cache.set(f"datasets-analisis:revision:usuario:{id_usuario}", uuid4().hex, timeout=None)
        cache.set("datasets-analisis:revision:admin", uuid4().hex, timeout=None)
    except Exception:
        logger.warning("Sin invalidación Redis para datasets de análisis", exc_info=True)


def datasets_analisis_en_cache(request, *, global_admin: bool, calcular):
    """Usa Redis si responde; en caso de fallo obtiene los datos de PostgreSQL."""
    segundos = _segundos_cache()
    if segundos <= 0:
        return calcular()
    try:
        revision_key = (
            "datasets-analisis:revision:admin"
            if global_admin else f"datasets-analisis:revision:usuario:{request.user.pk}"
        )
        revision = cache.get(revision_key, "v1")
        token = (
            f"{global_admin}:{request.user.pk}:{revision}:{request.scheme}:"
            f"{request.get_host()}:{request.path}:{request.query_params.urlencode()}"
        )
        clave = f"datasets-analisis:datos:{hashlib.sha256(token.encode()).hexdigest()}"
        anterior = cache.get(clave)
        if anterior is not None:
            return anterior
    except Exception:
        logger.warning("Redis no disponible para datasets de análisis", exc_info=True)
        return calcular()

    datos = calcular()
    try:
        cache.set(clave, datos, timeout=segundos)
    except Exception:
        logger.warning("Sin caché Redis para datasets de análisis", exc_info=True)
    return datos


def muestras_con_totales(*, global_admin=False, usuario=None):
    """La consulta grande solo cuenta Analisis; nunca serializa Particula."""
    ultimo = (
        Analisis.objects.filter(
            fk_muestra_id=OuterRef("pk"), fk_usuario_id=OuterRef("fk_usuario_id")
        ).order_by("-fecha_analisis", "-pk")
    )
    muestras = Muestra.objects.select_related("fk_usuario")
    if not global_admin:
        muestras = muestras.filter(fk_usuario=usuario)

    return (
        muestras.annotate(
            total_imagenes=Count(
                "analisis", filter=Q(analisis__fk_usuario_id=F("fk_usuario_id"))
            ),
            en_cola=Count(
                "analisis",
                filter=Q(analisis__fk_usuario_id=F("fk_usuario_id"), analisis__estado="EN_COLA"),
            ),
            en_proceso=Count(
                "analisis",
                filter=Q(analisis__fk_usuario_id=F("fk_usuario_id"), analisis__estado="EN_PROCESO"),
            ),
            completados=Count(
                "analisis",
                filter=Q(analisis__fk_usuario_id=F("fk_usuario_id"), analisis__estado="COMPLETADO"),
            ),
            errores=Count(
                "analisis",
                filter=Q(analisis__fk_usuario_id=F("fk_usuario_id"), analisis__estado="ERROR"),
            ),
            ultima_fecha=Max(
                "analisis__fecha_analisis",
                filter=Q(analisis__fk_usuario_id=F("fk_usuario_id")),
            ),
            ultima_imagen_id=Subquery(ultimo.values("pk")[:1]),
            ultima_imagen_estado=Subquery(ultimo.values("estado")[:1]),
            ultima_imagen_original=Subquery(ultimo.values("ruta_imagen_original")[:1]),
            ultima_imagen_anotada=Subquery(ultimo.values("ruta_imagen_segmentada")[:1]),
        )
        .annotate(
            estado_dataset=Case(
                When(total_imagenes=0, then=Value("SIN_IMAGENES")),
                When(en_proceso__gt=0, then=Value("EN_PROCESO")),
                When(en_cola__gt=0, then=Value("EN_COLA")),
                When(total_imagenes=F("completados"), then=Value("COMPLETADO")),
                When(total_imagenes=F("errores"), then=Value("ERROR")),
                default=Value("PARCIAL"),
                output_field=CharField(),
            )
        )
        .order_by("-fecha_registro", "-pk")
    )


def totales_particulas(muestras):
    """Agrupa partículas con una sola consulta para las muestras de la página."""
    ids = [muestra.pk for muestra in muestras]
    if not ids:
        return {}
    filas = (
        Particula.objects.filter(
            fk_analisis__fk_muestra_id__in=ids,
            fk_analisis__fk_usuario_id=F("fk_analisis__fk_muestra__fk_usuario_id"),
        )
        .values("fk_analisis__fk_muestra_id")
        .annotate(total=Count("pk"))
    )
    return {fila["fk_analisis__fk_muestra_id"]: fila["total"] for fila in filas}


def url_archivo(request, id_analisis, tipo, nombre):
    if not id_analisis or not nombre:
        return None
    return request.build_absolute_uri(
        reverse("analisis-private-media", args=[id_analisis, tipo])
    )


def resumen_dataset(muestra, request, total_particulas=0):
    ruta_original = url_archivo(
        request, muestra.ultima_imagen_id, "original", muestra.ultima_imagen_original
    )
    ruta_anotada = url_archivo(
        request, muestra.ultima_imagen_id, "anotada", muestra.ultima_imagen_anotada
    )
    usuario = muestra.fk_usuario
    return {
        "id_muestra": muestra.pk,
        "codigo": muestra.codigo,
        "punto_monitoreo": muestra.punto_monitoreo,
        "latitud": str(muestra.latitud) if muestra.latitud is not None else None,
        "longitud": str(muestra.longitud) if muestra.longitud is not None else None,
        "fecha_colecta": muestra.fecha_colecta.isoformat(),
        "observaciones": muestra.observaciones,
        "fecha_registro": muestra.fecha_registro.isoformat(),
        "total_imagenes": muestra.total_imagenes,
        "total_analisis": muestra.total_imagenes,
        "total_particulas": total_particulas,
        "estado": muestra.estado_dataset,
        "estados": {
            "EN_COLA": muestra.en_cola,
            "EN_PROCESO": muestra.en_proceso,
            "COMPLETADO": muestra.completados,
            "ERROR": muestra.errores,
        },
        "ultima_fecha": muestra.ultima_fecha.isoformat() if muestra.ultima_fecha else None,
        "preview_url": ruta_anotada or ruta_original,
        "imagen_reciente": (
            {
                "id_analisis": muestra.ultima_imagen_id,
                "estado": muestra.ultima_imagen_estado,
                "fecha_analisis": muestra.ultima_fecha.isoformat() if muestra.ultima_fecha else None,
                "ruta_imagen_original": ruta_original,
                "ruta_imagen_segmentada": ruta_anotada,
            }
            if muestra.ultima_imagen_id else None
        ),
        "usuario": {
            "id_usuario": usuario.pk,
            "username": usuario.username,
            "nombre_completo": f"{usuario.nombres} {usuario.apellidos}".strip(),
            "email": usuario.email,
        },
    }


def imagenes_dataset(muestra, request):
    """Detalle ligero: 1 consulta por grupo, sin traer objetos Particula."""
    analisis = (
        Analisis.objects.filter(fk_muestra=muestra, fk_usuario_id=muestra.fk_usuario_id)
        .annotate(total_particulas=Count("particulas"))
        .order_by("-fecha_analisis", "-pk")
    )
    return [
        {
            "id_analisis": imagen.pk,
            "estado": imagen.estado,
            "modelo_version": imagen.modelo_version,
            "canal_led": imagen.canal_led,
            "fecha_analisis": imagen.fecha_analisis.isoformat(),
            "fecha_inicio_procesamiento": imagen.fecha_inicio_procesamiento.isoformat()
            if imagen.fecha_inicio_procesamiento else None,
            "fecha_fin_procesamiento": imagen.fecha_fin_procesamiento.isoformat()
            if imagen.fecha_fin_procesamiento else None,
            "tiempo_procesamiento_s": str(imagen.tiempo_procesamiento_s)
            if imagen.tiempo_procesamiento_s is not None else None,
            "error_procesamiento": imagen.error_procesamiento,
            "total_particulas": imagen.total_particulas,
            "ruta_imagen_original": url_archivo(
                request, imagen.pk, "original", imagen.ruta_imagen_original.name
            ),
            "ruta_imagen_segmentada": url_archivo(
                request, imagen.pk, "anotada", imagen.ruta_imagen_segmentada.name
            ),
        }
        for imagen in analisis
    ]


def lotes_con_totales(*, global_admin=False, usuario=None):
    """DatasetM real, con 1 fila por lote incluso si comparte Muestra.

    Todos los contadores se calculan en SQL, sin cargar las partículas.
    DatasetM de entrenamiento antiguos (sin fk_muestra) no entran en el historial.
    """
    ultimo = Analisis.objects.filter(
        fk_dataset_id=OuterRef("pk"),
        fk_usuario_id=OuterRef("fk_usuario_id"),
        fk_muestra_id=OuterRef("fk_muestra_id"),
    ).order_by("-fecha_analisis", "-pk")
    lotes = Dataset.objects.filter(fk_muestra__isnull=False).select_related(
        "fk_muestra", "fk_usuario"
    )
    if not global_admin:
        lotes = lotes.filter(fk_usuario=usuario)
    de_su_lote = Q(
        analisis__fk_usuario_id=F("fk_usuario_id"),
        analisis__fk_muestra_id=F("fk_muestra_id"),
    )
    lotes = lotes.annotate(
        imagenes_contadas=Count("analisis", filter=de_su_lote),
        en_cola=Count("analisis", filter=de_su_lote & Q(analisis__estado="EN_COLA")),
        en_proceso=Count("analisis", filter=de_su_lote & Q(analisis__estado="EN_PROCESO")),
        completados=Count("analisis", filter=de_su_lote & Q(analisis__estado="COMPLETADO")),
        errores=Count("analisis", filter=de_su_lote & Q(analisis__estado="ERROR")),
        ultima_fecha=Max("analisis__fecha_analisis", filter=de_su_lote),
        ultima_imagen_id=Subquery(ultimo.values("pk")[:1]),
        ultima_imagen_estado=Subquery(ultimo.values("estado")[:1]),
        ultima_imagen_original=Subquery(ultimo.values("ruta_imagen_original")[:1]),
        ultima_imagen_anotada=Subquery(ultimo.values("ruta_imagen_segmentada")[:1]),
    )
    return lotes.annotate(
        estado_dataset=Case(
            When(imagenes_contadas=0, then=Value("SIN_IMAGENES")),
            When(en_proceso__gt=0, then=Value("EN_PROCESO")),
            When(en_cola__gt=0, then=Value("EN_COLA")),
            When(imagenes_contadas=F("completados"), then=Value("COMPLETADO")),
            When(imagenes_contadas=F("errores"), then=Value("ERROR")),
            default=Value("PARCIAL"),
            output_field=CharField(),
        )
    ).order_by("-fecha_creacion", "-pk")


def totales_particulas_lotes(lotes):
    """Una sola consulta de agregación para los lotes de la página."""
    ids = [lote.pk for lote in lotes]
    if not ids:
        return {}
    rows = (
        Particula.objects.filter(
            fk_analisis__fk_dataset_id__in=ids,
            fk_analisis__fk_usuario_id=F("fk_analisis__fk_dataset__fk_usuario_id"),
            fk_analisis__fk_muestra_id=F("fk_analisis__fk_dataset__fk_muestra_id"),
        )
        .values("fk_analisis__fk_dataset_id")
        .annotate(total=Count("pk"))
    )
    return {row["fk_analisis__fk_dataset_id"]: row["total"] for row in rows}


def resumen_lote(lote, request, total_particulas=0):
    muestra = lote.fk_muestra
    original = url_archivo(
        request, lote.ultima_imagen_id, "original", lote.ultima_imagen_original
    )
    anotada = url_archivo(
        request, lote.ultima_imagen_id, "anotada", lote.ultima_imagen_anotada
    )
    usuario = lote.fk_usuario
    return {
        "id_dataset": lote.pk,
        "nombre": lote.nombre,
        "version": lote.version,
        "id_muestra": muestra.pk,
        "codigo": muestra.codigo,
        "punto_monitoreo": muestra.punto_monitoreo,
        "latitud": str(muestra.latitud) if muestra.latitud is not None else None,
        "longitud": str(muestra.longitud) if muestra.longitud is not None else None,
        "fecha_colecta": muestra.fecha_colecta.isoformat(),
        "observaciones": muestra.observaciones,
        "fecha_registro": lote.fecha_creacion.isoformat(),
        "total_imagenes": lote.imagenes_contadas,
        "total_analisis": lote.imagenes_contadas,
        "total_particulas": total_particulas,
        "estado": lote.estado_dataset,
        "estados": {
            "EN_COLA": lote.en_cola,
            "EN_PROCESO": lote.en_proceso,
            "COMPLETADO": lote.completados,
            "ERROR": lote.errores,
        },
        "ultima_fecha": lote.ultima_fecha.isoformat() if lote.ultima_fecha else None,
        "preview_url": anotada or original,
        "imagen_reciente": (
            {
                "id_analisis": lote.ultima_imagen_id,
                "estado": lote.ultima_imagen_estado,
                "fecha_analisis": lote.ultima_fecha.isoformat()
                if lote.ultima_fecha else None,
                "ruta_imagen_original": original,
                "ruta_imagen_segmentada": anotada,
            }
            if lote.ultima_imagen_id else None
        ),
        "usuario": {
            "id_usuario": usuario.pk,
            "username": usuario.username,
            "nombre_completo": f"{usuario.nombres} {usuario.apellidos}".strip(),
            "email": usuario.email,
        },
    }


def imagenes_lote(lote, request):
    """Solo incluye análisis del lote, nunca otros de la misma muestra."""
    registros = (
        Analisis.objects.filter(
            fk_dataset=lote, fk_muestra=lote.fk_muestra,
            fk_usuario_id=lote.fk_usuario_id,
        )
        .annotate(total_particulas=Count("particulas"))
        .order_by("-fecha_analisis", "-pk")
    )
    return [
        {
            "id_analisis": registro.pk,
            "id_dataset": lote.pk,
            "estado": registro.estado,
            "modelo_version": registro.modelo_version,
            "canal_led": registro.canal_led,
            "fecha_analisis": registro.fecha_analisis.isoformat(),
            "fecha_inicio_procesamiento": registro.fecha_inicio_procesamiento.isoformat()
            if registro.fecha_inicio_procesamiento else None,
            "fecha_fin_procesamiento": registro.fecha_fin_procesamiento.isoformat()
            if registro.fecha_fin_procesamiento else None,
            "tiempo_procesamiento_s": str(registro.tiempo_procesamiento_s)
            if registro.tiempo_procesamiento_s is not None else None,
            "error_procesamiento": registro.error_procesamiento,
            "total_particulas": registro.total_particulas,
            "ruta_imagen_original": url_archivo(
                request, registro.pk, "original", registro.ruta_imagen_original.name
            ),
            "ruta_imagen_segmentada": url_archivo(
                request, registro.pk, "anotada", registro.ruta_imagen_segmentada.name
            ),
        }
        for registro in registros
    ]


class DatasetAnalisisEnProcesoError(ValueError):
    """No se puede eliminar un lote con tareas Celery pendientes o ejecutándose."""


def _archivo_aun_referenciado(nombre):
    """Protege también ficheros compartidos con otros análisis o catálogos.

    Todos estos FileField usan el almacenamiento de medios por defecto. Una
    referencia a la misma ruta en cualquier tabla hace conservadora la limpieza.
    """
    return (
        Analisis.objects.filter(
            Q(ruta_imagen_original=nombre) | Q(ruta_imagen_segmentada=nombre)
        ).exists()
        or Imagen.objects.filter(ruta_archivo=nombre).exists()
        or Dataset.objects.filter(archivo=nombre).exists()
        or Entrenamiento.objects.filter(ruta_modelo=nombre).exists()
    )


def _finalizar_eliminacion(id_usuario, archivos):
    """Después del commit, invalida caché y retira archivos sin referencias.

    Un error del storage no revierte las filas ya eliminadas. Se registra para
    una limpieza posterior; borrar antes del commit perdería medios al rollback.
    """
    invalidar_historial(id_usuario)
    invalidar_datasets_analisis(id_usuario)
    for storage, nombre in archivos:
        try:
            if not _archivo_aun_referenciado(nombre):
                storage.delete(nombre)
        except Exception:
            logger.exception("No se pudo limpiar el archivo %s del dataset eliminado", nombre)


def eliminar_dataset_analisis(id_muestra):
    """Elimina físicamente Particula -> Analisis -> Muestra de forma atómica.

    El bloqueo de la Muestra impide altas concurrentes de Analisis mediante la
    clave foránea en PostgreSQL. Los Analisis existentes también se bloquean y
    se rechaza la eliminación mientras hay trabajo en cola o en curso.
    """
    with transaction.atomic():
        muestra = get_object_or_404(Muestra.objects.select_for_update(), pk=id_muestra)
        imagenes = list(
            Analisis.objects.select_for_update()
            .filter(fk_muestra=muestra)
            .order_by("pk")
            .only("pk", "estado", "ruta_imagen_original", "ruta_imagen_segmentada")
        )
        if any(imagen.estado not in {"COMPLETADO", "ERROR"} for imagen in imagenes):
            raise DatasetAnalisisEnProcesoError(
                "Hay imágenes en cola o procesándose. Espera a que finalicen antes de eliminar."
            )

        archivos = {}
        for imagen in imagenes:
            for campo in (imagen.ruta_imagen_original, imagen.ruta_imagen_segmentada):
                if campo.name:
                    # Un nombre físico repetido se elimina una sola vez.
                    archivos[(id(campo.storage), campo.name)] = (campo.storage, campo.name)

        ids = [imagen.pk for imagen in imagenes]
        particulas_eliminadas = 0
        if ids:
            # Estas relaciones tienen on_delete=PROTECT: eliminar en este orden.
            particulas_eliminadas, _ = Particula.objects.filter(
                fk_analisis_id__in=ids
            ).delete()
            Analisis.objects.filter(pk__in=ids).delete()
        id_usuario = muestra.fk_usuario_id
        muestra.delete()

        transaction.on_commit(
            lambda: _finalizar_eliminacion(id_usuario, tuple(archivos.values()))
        )
        return {
            "id_muestra": id_muestra,
            "eliminado": True,
            "analisis_eliminados": len(ids),
            "particulas_eliminadas": particulas_eliminadas,
            "archivos_programados": len(archivos),
        }


def eliminar_lote_analisis(id_dataset):
    """Borra SOLO un lote DATASETM; conserva la Muestra y sus otros lotes.

    Las imágenes y partículas se retiran dentro de la transacción. Los archivos
    físicos se eliminan tras el commit únicamente si no están referenciados.
    """
    with transaction.atomic():
        lote = get_object_or_404(
            Dataset.objects.select_for_update(), pk=id_dataset, fk_muestra__isnull=False
        )
        # Protege de cambios concurrentes entre la muestra y el lote en PG.
        Muestra.objects.select_for_update().get(pk=lote.fk_muestra_id)
        imagenes = list(
            Analisis.objects.select_for_update()
            .filter(fk_dataset=lote)
            .order_by("pk")
            .only("pk", "estado", "ruta_imagen_original", "ruta_imagen_segmentada")
        )
        if any(imagen.estado not in {"COMPLETADO", "ERROR"} for imagen in imagenes):
            raise DatasetAnalisisEnProcesoError(
                "Hay imágenes en cola o procesándose. Espera a que finalicen antes de eliminar."
            )

        archivos = {}
        for imagen in imagenes:
            for campo in (imagen.ruta_imagen_original, imagen.ruta_imagen_segmentada):
                if campo.name:
                    archivos[(id(campo.storage), campo.name)] = (campo.storage, campo.name)
        ids = [imagen.pk for imagen in imagenes]
        particulas_eliminadas = 0
        if ids:
            particulas_eliminadas, _ = Particula.objects.filter(
                fk_analisis_id__in=ids
            ).delete()
            Analisis.objects.filter(pk__in=ids).delete()
        id_usuario = lote.fk_usuario_id
        id_muestra = lote.fk_muestra_id
        lote.delete()
        transaction.on_commit(
            lambda: _finalizar_eliminacion(id_usuario, tuple(archivos.values()))
        )
        return {
            "id_dataset": id_dataset,
            "id_muestra": id_muestra,
            "eliminado": True,
            "analisis_eliminados": len(ids),
            "particulas_eliminadas": particulas_eliminadas,
            "archivos_programados": len(archivos),
        }
