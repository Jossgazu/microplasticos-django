"""Orquestación entre la inferencia YOLO y la persistencia del análisis."""

from decimal import Decimal
from time import perf_counter

from django.core.files.base import ContentFile
from django.db import transaction

from ..models import Analisis, Particula
from .inferencia import servicio_yolo


def ejecutar_analisis(analisis: Analisis) -> Analisis:
    """Procesa YOLO fuera de la transacción y confirma resultados de forma atómica.

    El lock corto final protege frente a una reentrega de la misma tarea.
    """
    if analisis.estado == "COMPLETADO":
        return analisis
    inicio = perf_counter()
    try:
        resultado = servicio_yolo.analizar(analisis.ruta_imagen_original.path)
    finally:
        analisis.ruta_imagen_original.close()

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
        )
        for detector in resultado["detecciones"]
    ]
    with transaction.atomic():
        actual = Analisis.objects.select_for_update().get(pk=analisis.pk)
        if actual.estado == "COMPLETADO":
            return actual
        # Reintentos y redelivery no deben duplicar partículas.
        actual.particulas.all().delete()
        Particula.objects.bulk_create(particulas)
        actual.ruta_imagen_segmentada.save(
            "anotada.jpg",
            ContentFile(resultado["imagen_anotada"]),
            save=False,
        )
        actual.modelo_version = resultado["modelo_version"]
        actual.tiempo_procesamiento_s = Decimal(str(round(perf_counter() - inicio, 2)))
        actual.error_procesamiento = ""
        actual.estado = "COMPLETADO"
        actual.save(
            update_fields=[
                "ruta_imagen_segmentada", "modelo_version", "tiempo_procesamiento_s",
                "error_procesamiento", "estado",
            ]
        )
    return actual
