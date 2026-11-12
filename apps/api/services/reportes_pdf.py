"""Informe PDF de análisis: datos de Django -> plantilla HTML -> PDF A4.

No se accede a URLs suministradas por el usuario ni se publican rutas privadas.
Las imágenes se leen exclusivamente del storage del análisis ya autorizado.
"""

import base64
import io
from collections import Counter
from statistics import median

from django.template.loader import render_to_string
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError


def _numero(valor, decimales=1):
    if valor is None:
        return "—"
    return f"{float(valor):,.{decimales}f}".replace(",", " ")


def _fecha(valor, hora=False):
    if valor is None:
        return "—"
    if hora:
        valor = timezone.localtime(valor) if timezone.is_aware(valor) else valor
        return valor.strftime("%d/%m/%Y %H:%M")
    return valor.strftime("%d/%m/%Y")


def _miniatura(analisis):
    """Genera una vista previa pequeña sin exponer el endpoint private-media.

    El reporte no falla si la imagen ya no existe en el almacenamiento.
    Evita incorporar en base64 archivos enormes al documento PDF.
    """
    for archivo in (analisis.ruta_imagen_segmentada, analisis.ruta_imagen_original):
        if not archivo or not archivo.name:
            continue
        try:
            with archivo.open("rb") as origen:
                with Image.open(origen) as imagen:
                    if imagen.width * imagen.height > 30_000_000:
                        continue
                    miniatura = ImageOps.exif_transpose(imagen)
                    miniatura.thumbnail((850, 620), Image.Resampling.LANCZOS)
                    if miniatura.mode == "RGBA":
                        fondo = Image.new("RGB", miniatura.size, "white")
                        fondo.paste(miniatura, mask=miniatura.getchannel("A"))
                        miniatura = fondo
                    elif miniatura.mode != "RGB":
                        miniatura = miniatura.convert("RGB")
                    buffer = io.BytesIO()
                    miniatura.save(buffer, format="JPEG", quality=78, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
            continue
    return None


def _longitud_caja(particula):
    caja = particula.bbox_xyxy
    escala = particula.escala_um_por_pixel
    if not isinstance(caja, list) or len(caja) != 4 or escala is None:
        return None
    try:
        x1, y1, x2, y2 = [float(numero) for numero in caja]
        if x2 <= x1 or y2 <= y1 or float(escala) <= 0:
            return None
        return max(x2 - x1, y2 - y1) * float(escala)
    except (ValueError, TypeError, OverflowError):
        return None


def _color(particula):
    rgb = particula.color_rgb
    if not isinstance(rgb, list) or len(rgb) != 3:
        return "—", None
    if not all(isinstance(item, int) and not isinstance(item, bool) and 0 <= item <= 255 for item in rgb):
        return "—", None
    return ", ".join(map(str, rgb)), f"rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"


def contexto_informe(analisis):
    """Crea un contexto inmutable para renderizar el HTML y el PDF."""
    analisis = list(analisis)
    muestra = analisis[0].fk_muestra
    imagenes = []
    filas = []
    formas = Counter()
    confianzas = []
    areas = []

    for indice, item in enumerate(analisis, start=1):
        particulas = list(item.particulas.all())
        imagenes.append({
            "indice": indice,
            "id": item.pk,
            "modelo": item.modelo_version,
            "canal": item.canal_led,
            "estado": item.estado.replace("_", " ").capitalize(),
            "fecha": _fecha(item.fecha_analisis, hora=True),
            "total": len(particulas),
            "vista": _miniatura(item),
        })
        for particula in particulas:
            forma = (particula.clase_n4 or "SIN CLASIFICAR").replace("_", " ").capitalize()
            formas[forma] += 1
            confianza = float(particula.confianza_n4) if particula.confianza_n4 is not None else None
            if confianza is not None:
                confianzas.append(confianza)
            if particula.area_um2 is not None:
                areas.append(float(particula.area_um2))
            rgb, swatch = _color(particula)
            filas.append({
                "id": particula.pk,
                "imagen": indice,
                "forma": forma,
                "area": _numero(particula.area_um2),
                "longitud": _numero(_longitud_caja(particula)),
                "rgb": rgb,
                "swatch": swatch,
                "confianza_baja": confianza is not None and confianza < 0.4,
            })

    total = len(filas)
    distribucion = [
        {"forma": forma, "total": cantidad, "porcentaje": round(cantidad * 100 / total, 1)}
        for forma, cantidad in sorted(formas.items(), key=lambda item: (-item[1], item[0]))
    ]
    return {
        "dataset_id": analisis[0].fk_dataset_id,
        "dataset_nombre": (
            analisis[0].fk_dataset.nombre
            if analisis[0].fk_dataset_id else None
        ),
        "codigo": muestra.codigo,
        "punto": muestra.punto_monitoreo,
        "fecha_colecta": _fecha(muestra.fecha_colecta),
        "observaciones": muestra.observaciones,
        "fecha_emision": _fecha(timezone.now(), hora=True),
        "imagenes": imagenes,
        "filas": filas,
        "distribucion": distribucion,
        "total_imagenes": len(imagenes),
        "total_particulas": total,
        "confianza_mediana": _numero(median(confianzas), 2) if confianzas else "—",
        "area_mediana": _numero(median(areas)) if areas else "—",
        "requieren_revision": sum(fila["confianza_baja"] for fila in filas),
    }


def html_informe(analisis):
    """La misma plantilla Django es la única fuente del diseño de impresión."""
    return render_to_string("api/reporte_pdf.html", contexto_informe(analisis))


def generar_pdf(analisis):
    """Convierte a PDF los estilos y el HTML; no usa impresión del navegador."""
    from xhtml2pdf import pisa

    pdf = io.BytesIO()
    resultado = pisa.CreatePDF(io.BytesIO(html_informe(analisis).encode("utf-8")), dest=pdf)
    if resultado.err:
        raise RuntimeError("No se pudo generar el documento PDF.")
    return pdf.getvalue()
