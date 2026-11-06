"""Normalización de etiquetas de los detectores YOLO.

La aplicación reporta dos categorías de forma: fibra y fragmento. El
experimento del notebook tiene una subclase adicional llamada fibra azul,
que se suma a fibra en los reportes actuales.
"""

import re
import unicodedata


def clase_forma_yolo(nombre: str) -> str | None:
    texto = unicodedata.normalize("NFKD", str(nombre).lower())
    texto = "".join(letra for letra in texto if not unicodedata.combining(letra))
    texto = re.sub(r"[_\s-]+", " ", texto).strip()
    alias = {
        "fibra": "fibra",
        "fiber": "fibra",
        "fibra azul": "fibra",
        "blue fiber": "fibra",
        "fiber blue": "fibra",
        "fragmento": "fragmento",
        "fragment": "fragmento",
    }
    return alias.get(texto)


def validar_clases_forma(nombres) -> None:
    """Valida dos clases de forma, o tres si hay subclase fibra azul."""
    if isinstance(nombres, dict):
        etiquetas = list(nombres.values())
    elif isinstance(nombres, (list, tuple)):
        etiquetas = list(nombres)
    else:
        raise ValueError("El modelo YOLO no contiene nombres de clases válidos.")

    originales = {
        re.sub(r"[_\s-]+", " ", str(nombre).lower().strip())
        for nombre in etiquetas
    }
    categorias = {clase_forma_yolo(nombre) for nombre in etiquetas}
    if len(etiquetas) not in (2, 3) or categorias != {"fibra", "fragmento"}:
        raise ValueError(
            "Las clases compatibles son 'fibra' y 'fragmento'; "
            "también se admite 'fibra azul' como tercera clase."
        )
    if len(etiquetas) != len(originales):
        raise ValueError("El checkpoint contiene nombres de clase duplicados.")
    if len(etiquetas) == 3 and not any(
        nombre in {"fibra azul", "blue fiber", "fiber blue"} for nombre in originales
    ):
        raise ValueError(
            "El modelo de tres clases debe diferenciar 'fibra azul' de 'fibra'."
        )
