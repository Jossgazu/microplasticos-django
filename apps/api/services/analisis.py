"""Orquestación entre la inferencia YOLO y la persistencia del análisis."""

from decimal import Decimal
from time import perf_counter

from django.core.files.base import ContentFile
from django.db import transaction

from ..models import Analisis, Particula
from .inferencia import servicio_yolo


@transaction.atomic
def ejecutar_analisis(analisis: Analisis) -> Analisis:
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
        )
        for detector in resultado["detecciones"]
    ]
    Particula.objects.bulk_create(particulas)

    analisis.ruta_imagen_segmentada.save(
        f"analisis_{analisis.pk}_anotada.jpg",
        ContentFile(resultado["imagen_anotada"]),
        save=False,
    )
    analisis.modelo_version = resultado["modelo_version"]
    analisis.tiempo_procesamiento_s = Decimal(str(round(perf_counter() - inicio, 2)))
    analisis.estado = "COMPLETADO"
    analisis.save(
        update_fields=[
            "ruta_imagen_segmentada",
            "modelo_version",
            "tiempo_procesamiento_s",
            "estado",
        ]
    )
    return analisis
