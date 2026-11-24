"""Estimaciones volumétricas hipotéticas a partir de medidas 2D verificadas.

Este módulo no usa la clase YOLO como evidencia de profundidad ni asigna
volumen por defecto. La elección de geometría y su validación corresponden a
un protocolo de laboratorio externo a la inferencia automática.
"""

from __future__ import annotations

import math
from typing import Any


def _positivo_finito(valor: Any) -> float | None:
    if isinstance(valor, bool):
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    return numero if math.isfinite(numero) and numero > 0 else None


def _tiene_mascara(particula: Any) -> bool:
    vertices = getattr(particula, "segmentacion_xy", None)
    if not isinstance(vertices, (list, tuple)) or len(vertices) < 3:
        return False
    puntos = []
    for vertice in vertices:
        if not isinstance(vertice, (list, tuple)) or len(vertice) != 2:
            return False
        try:
            x, y = (float(vertice[0]), float(vertice[1]))
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(x) or not math.isfinite(y):
            return False
        puntos.append((x, y))
    # Tres puntos repetidos o colineales no constituyen una máscara de área.
    doble_area = sum(
        x1 * y2 - x2 * y1
        for (x1, y1), (x2, y2) in zip(puntos, puntos[1:] + puntos[:1])
    )
    return math.isfinite(doble_area) and abs(doble_area) > 0


def dimensiones_caja_um(particula: Any) -> tuple[float, float] | None:
    """Lados mayor y menor del bbox; no representa el eje de una fibra."""
    caja = getattr(particula, "bbox_xyxy", None)
    escala = _positivo_finito(getattr(particula, "escala_um_por_pixel", None))
    if escala is None or not isinstance(caja, (list, tuple)) or len(caja) != 4:
        return None
    if any(isinstance(v, bool) for v in caja):
        return None
    try:
        x1, y1, x2, y2 = map(float, caja)
        if not all(map(math.isfinite, (x1, y1, x2, y2))):
            return None
        lados = ((x2 - x1) * escala, (y2 - y1) * escala)
        if all(_positivo_finito(v) is not None for v in lados):
            return max(lados), min(lados)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def diametro_equivalente_2d(particula: Any) -> float | None:
    """Círculo de igual área segmentada; no es diámetro transversal."""
    if not _tiene_mascara(particula) or _positivo_finito(
        getattr(particula, "escala_um_por_pixel", None)
    ) is None:
        return None
    area = _positivo_finito(getattr(particula, "area_um2", None))
    return _positivo_finito(2 * math.sqrt(area / math.pi)) if area is not None else None


def estimar_volumen_particula(
    particula: Any,
    *,
    hipotesis_geometrica: str | None = None,
    morfologia_verificada: bool = False,
    longitud_eje_px: float | None = None,
    diametro_transversal_px: float | None = None,
) -> dict[str, Any] | None:
    """Devuelve una ESTIMACIÓN 3D explícita o None si faltan evidencias.

    La partícula expone los atributos de Particula (sin realizar consultas ni
    alterar el objeto). Se exige máscara original y escala positiva en ambos
    modelos. La bandera morfologia_verificada solo debe ponerse en True tras
    validación independiente por un analista.

    ESFERA: fragmento redondeado cuya proyección puede modelarse como círculo.
      A = area_um2 de MÁSCARA; r = sqrt(A/pi); V = 4*pi*r^3/3.
    CILINDRO: fibra de sección circular con longitud sobre eje y diámetro
      transversal medidos sobre imagen calibrada, NO lados del bbox.
      V = pi*(D/2)^2*L.

    1 µm³ = 1e-12 cm³. Nunca representa volumen real medido ni profundidad.
    """
    if morfologia_verificada is not True or not _tiene_mascara(particula):
        return None

    escala = _positivo_finito(getattr(particula, "escala_um_por_pixel", None))
    if escala is None:
        return None

    clase = str(getattr(particula, "clase_n4", "")).upper().strip()
    formula: str
    detalles: dict[str, Any]

    if hipotesis_geometrica == "ESFERA" and clase == "FRAGMENTO":
        area_um2 = _positivo_finito(getattr(particula, "area_um2", None))
        if area_um2 is None:
            return None
        radio_um = math.sqrt(area_um2 / math.pi)
        try:
            volumen_um3 = (4.0 / 3.0) * math.pi * radio_um**3
        except OverflowError:
            return None
        formula = "V = (4/3)·π·(√(A_máscara/π))³"
        detalles = {
            "area_mascara_um2": area_um2,
            "radio_equivalente_um": radio_um,
            "supuestos": [
                "La proyección segmentada representa el área de un círculo equivalente.",
                "La partícula se aproxima a una esfera por verificación morfológica externa.",
            ],
        }
    elif hipotesis_geometrica == "CILINDRO" and clase == "FIBRA":
        longitud_px = _positivo_finito(longitud_eje_px)
        diametro_px = _positivo_finito(diametro_transversal_px)
        if longitud_px is None or diametro_px is None or longitud_px <= diametro_px:
            return None
        longitud_um = longitud_px * escala
        diametro_um = diametro_px * escala
        volumen_um3 = math.pi * (diametro_um / 2) ** 2 * longitud_um
        formula = "V = π·(D_transversal/2)²·L_eje"
        detalles = {
            "longitud_eje_um": longitud_um,
            "diametro_transversal_um": diametro_um,
            "supuestos": [
                "La fibra tiene sección transversal circular y diámetro aproximadamente uniforme.",
                "L_eje y D_transversal fueron medidos y validados sobre una máscara calibrada.",
                "El diámetro visible se utiliza como hipótesis de espesor físico.",
            ],
        }
    else:
        return None

    volumen_cm3 = volumen_um3 * 1e-12
    if not math.isfinite(volumen_cm3) or volumen_cm3 <= 0:
        return None

    return {
        "estado": "ESTIMADO",
        "modelo_geometrico": hipotesis_geometrica,
        "formula": formula,
        "volumen_cm3": volumen_cm3,
        "volumen_um3": volumen_um3,
        "escala_um_por_pixel": escala,
        "fuente_area": "MASCARA",
        "morfologia_verificada": True,
        "limitacion": (
            "Volumen hipotético inferido de imagen 2D; no hay medición directa de "
            "profundidad, espesor ni identidad química del material."
        ),
        **detalles,
    }
