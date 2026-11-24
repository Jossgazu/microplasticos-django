"""Orquestación entre la inferencia YOLO y la persistencia del análisis."""

import logging
from decimal import Decimal
from time import perf_counter

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction

from ..models import Analisis, Casilla, MediaImagen, Particula
from .casillas import indice_casilla_particula, servicio_casillas
from .inferencia import servicio_yolo

logger = logging.getLogger(__name__)


def ejecutar_analisis(analisis: Analisis) -> Analisis:
    """Procesa YOLO fuera de la transacción y confirma resultados de forma atómica.

    El lock corto final protege frente a una reentrega de la misma tarea.
    """
    if analisis.estado == "COMPLETADO":
        return analisis
    inicio = perf_counter()
    try:
        ruta_imagen = analisis.ruta_imagen_original.path
        resultado = servicio_yolo.analizar(ruta_imagen)
        # El auxiliar corre después del YOLO principal, con predict terminado.
        # Un error del auxiliar no cancela detecciones válidas de partículas.
        try:
            resultado_casillas = servicio_casillas.analizar(ruta_imagen)
        except Exception:
            logger.exception('Error no crítico del detector de casillas en análisis %s', analisis.pk)
            resultado_casillas = {
                'casillas': [],
                'estado_casillas': 'ERROR',
                'modelo_casillas_version': (
                    str(settings.BOXES_MODEL_VERSION)[:30] if settings.BOXES_MODEL_ENABLED else ''
                ),
            }
    finally:
        analisis.ruta_imagen_original.close()

    casillas_detectadas = resultado_casillas['casillas']
    particulas = [
        Particula(
            fk_analisis=analisis,
            area_um2=Decimal(str(detector["area_um2"])),
            perimetro_um=Decimal(str(detector["perimetro_um"])),
            circularidad=Decimal(str(detector["circularidad"])),
            convexidad=Decimal(str(detector["convexidad"])),
            clase_n1="NO_DETERMINADO",
            confianza_n1=None,
            clase_n2=None,
            confianza_n2=None,
            clase_n3=detector["color"],
            confianza_n3=None,
            clase_n4=detector["clase"].upper(),
            confianza_n4=Decimal(str(detector["confianza"])),
            bbox_xyxy=detector["bbox_xyxy"],
            segmentacion_xy=detector.get("segmentacion_xy"),
            color_rgb=detector.get("color_rgb"),
            fuente_color=detector.get("fuente_color", "CAJA"),
            escala_um_por_pixel=(
                Decimal(str(detector["escala_um_por_pixel"]))
                if detector.get("escala_um_por_pixel") is not None else None
            ),
            calibracion_verificada=(
                settings.UM_POR_PIXEL_VERIFICADA
                and detector.get("escala_um_por_pixel") is not None
                and float(detector["escala_um_por_pixel"]) == settings.UM_POR_PIXEL
            ),
        )
        for detector in resultado["detecciones"]
    ]
    with transaction.atomic():
        actual = Analisis.objects.select_for_update().get(pk=analisis.pk)
        if actual.estado == "COMPLETADO":
            return actual
        # Reintentos y redelivery no deben duplicar partículas.
        actual.particulas.all().delete()
        actual.casillas.all().delete()
        casillas_por_indice = {}
        for caja in casillas_detectadas:
            casilla = Casilla.objects.create(
                fk_analisis=actual,
                indice=caja['indice'],
                etiqueta=caja['etiqueta'],
                bbox_xyxy=caja['bbox_xyxy'],
                confianza=Decimal(str(caja['confianza'])),
            )
            casillas_por_indice[casilla.indice] = casilla
        for particula in particulas:
            indice = indice_casilla_particula(
                particula.bbox_xyxy, casillas_detectadas, particula.segmentacion_xy,
            )
            particula.fk_casilla = casillas_por_indice.get(indice)
        Particula.objects.bulk_create(particulas)
        actual.ruta_imagen_segmentada.save(
            "anotada.jpg",
            ContentFile(resultado["imagen_anotada"]),
            save=False,
        )
        actual.modelo_version = resultado["modelo_version"]
        actual.estado_casillas = resultado_casillas['estado_casillas']
        actual.modelo_casillas_version = resultado_casillas['modelo_casillas_version']
        actual.tiempo_procesamiento_s = Decimal(str(round(perf_counter() - inicio, 2)))
        actual.error_procesamiento = ""
        actual.estado = "COMPLETADO"
        actual.save(
            update_fields=[
                "ruta_imagen_segmentada", "modelo_version", "tiempo_procesamiento_s",
                "error_procesamiento", "estado", "estado_casillas",
                "modelo_casillas_version",
            ]
        )
        # Registrar el JPEG anotado tras guardar su FileField; en una
        # reentrega se actualiza la referencia sin duplicar metadatos o bytes.
        MediaImagen.registrar(actual, 'ANOTADA')
    return actual
