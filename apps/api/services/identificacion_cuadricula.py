"""Identificación física explícita del archivo original de micrografía.

El detector de casillas YOLO produce ordinales espaciales y no puede inferir
un código físico de laboratorio. Solo se acepta el patrón documentado de
nombre de imagen, por ejemplo ``LC C10.png``; nunca desde rutas UUID.
"""

import re
from pathlib import Path


def codigo_cuadricula_archivo(nombre_archivo):
    stem = Path(nombre_archivo or "").stem.strip()
    encontrado = re.match(
        r"^(L[A-Z])\s*[-_ ]?\s*(C\s*\d+)(?=$|[\s._(\-])",
        stem,
        re.IGNORECASE,
    )
    if not encontrado:
        return "", ""
    return encontrado.group(1).upper(), re.sub(r"\s+", "", encontrado.group(2)).upper()
