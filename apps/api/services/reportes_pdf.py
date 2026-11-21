"""Informe PDF de análisis: datos de Django -> plantilla HTML -> PDF A4.

No se accede a URLs suministradas por el usuario ni se publican rutas privadas.
Las imágenes se leen exclusivamente del storage del análisis ya autorizado.
"""

import base64
import io
import math
from collections import Counter
from statistics import median

from django.template.loader import render_to_string
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from .casillas import asociaciones_casillas_vigentes
from .identificacion_cuadricula import codigo_cuadricula_archivo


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
    dimensiones = _dimensiones_caja(particula)
    return dimensiones[0] if dimensiones else None


def _dimensiones_caja(particula):
    caja = particula.bbox_xyxy
    escala = particula.escala_um_por_pixel
    if not isinstance(caja, (list, tuple)) or len(caja) != 4 or escala is None:
        return None
    try:
        x1, y1, x2, y2 = [float(numero) for numero in caja]
        factor = float(escala)
        if not all(map(math.isfinite, (x1, y1, x2, y2, factor))) or x2 <= x1 or y2 <= y1 or factor <= 0:
            return None
        return max(x2 - x1, y2 - y1) * factor, min(x2 - x1, y2 - y1) * factor
    except (ValueError, TypeError, OverflowError):
        return None


def _diametro_equivalente_2d(particula):
    """Diámetro del círculo de área 2D equivalente, solo con máscara y escala."""
    if not particula.segmentacion_xy or particula.escala_um_por_pixel is None:
        return None
    try:
        area = float(particula.area_um2)
        escala = float(particula.escala_um_por_pixel)
        if all(map(math.isfinite, (area, escala))) and area > 0 and escala > 0:
            return 2 * math.sqrt(area / math.pi)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _color(particula):
    rgb = particula.color_rgb
    if not isinstance(rgb, list) or len(rgb) != 3:
        return "—", None
    if not all(isinstance(item, int) and not isinstance(item, bool) and 0 <= item <= 255 for item in rgb):
        return "—", None
    return ", ".join(map(str, rgb)), f"rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"


def _bbox_casilla(caja):
    """Coordenadas en píxeles de la imagen original, sin asumir calibración."""
    if not isinstance(caja, (list, tuple)) or len(caja) != 4:
        return "—"
    try:
        valores = [float(valor) for valor in caja]
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not all(math.isfinite(valor) for valor in valores):
        return "—"
    return (
        f"({valores[0]:.1f}, {valores[1]:.1f}) / "
        f"({valores[2]:.1f}, {valores[3]:.1f})"
    )


def _estado_casillas(estado):
    return {
        "NO_CONFIGURADO": "No configurado",
        "COMPLETADO": "Completado",
        "SIN_DETECCIONES": "Sin detecciones",
        "ERROR": "Error auxiliar",
    }.get(estado, "No informado")


def _nombre_original_media(analisis):
    """Nombre de laboratorio desde MEDIA, nunca desde la ruta UUID privada."""
    original = next(
        (media for media in analisis.archivos_media.all()
         if media.tipo == "ORIGINAL" and media.nombre_original),
        None,
    )
    return original.nombre_original if original else (analisis.nombre_archivo_original or "")


def contexto_informe(analisis):
    """Prepara un documento técnico reproducible sin inferir resultados no medidos."""
    analisis = list(analisis)
    muestra = analisis[0].fk_muestra
    imagenes = []
    filas = []
    filas_casillas = []
    filas_particulas_casillas = []
    formas = Counter()
    confianzas = []
    areas = []
    modelos = set()
    canales = set()
    sin_calibracion = 0
    colores = Counter()
    total_mascaras = 0

    for indice, item in enumerate(analisis, start=1):
        particulas = list(item.particulas.all())
        casillas = list(item.casillas.all())
        nombre_original = _nombre_original_media(item)
        asignaciones, conteos_casillas = asociaciones_casillas_vigentes(particulas, casillas)
        linea_fisica, cuadrante_fisico = codigo_cuadricula_archivo(nombre_original)
        codigo_fisico = f"{linea_fisica} / {cuadrante_fisico}" if linea_fisica and cuadrante_fisico else "No registrado"
        por_id_casilla = {casilla.pk: casilla for casilla in casillas}
        for casilla in sorted(casillas, key=lambda casilla: (casilla.indice, casilla.pk)):
            filas_casillas.append({
                "id": casilla.pk,
                "etiqueta": casilla.etiqueta,
                "cuadrante_fisico": codigo_fisico,
                "imagen": indice,
                "analisis_id": item.pk,
                "bbox": _bbox_casilla(casilla.bbox_xyxy),
                "confianza": _numero(casilla.confianza, 3),
                "cantidad": conteos_casillas[casilla.pk],
            })
        modelos.add(item.modelo_version)
        canales.add(item.canal_led)
        imagenes.append({
            "indice": indice,
            "id": item.pk,
            "nombre_original": nombre_original,
            "modelo": item.modelo_version,
            "modelo_casillas": item.modelo_casillas_version or "No configurado",
            "estado_casillas": _estado_casillas(item.estado_casillas),
            "total_casillas": len(casillas),
            "contadas_en_casillas": sum(conteos_casillas.values()),
            "canal": item.canal_led,
            "estado": item.estado.replace("_", " ").capitalize(),
            "fecha": _fecha(item.fecha_analisis, hora=True),
            "total": len(particulas),
            "cuadrante_fisico": codigo_fisico,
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
            if particula.escala_um_por_pixel is None:
                sin_calibracion += 1
            if particula.fuente_color == "MASCARA":
                total_mascaras += 1
            if particula.clase_n3:
                colores[particula.clase_n3.replace("_", " ").capitalize()] += 1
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
                "origen_area": "Máscara" if particula.segmentacion_xy else "Caja",
            })
            id_casilla = asignaciones.get(particula.pk)
            if id_casilla is not None and id_casilla in por_id_casilla:
                dimensiones = _dimensiones_caja(particula)
                filas_particulas_casillas.append({
                    "id": particula.pk,
                    "imagen": indice,
                    "casilla": por_id_casilla[id_casilla].etiqueta,
                    "cuadrante_fisico": codigo_fisico,
                    "forma": forma,
                    "color": (particula.clase_n3 or "No determinado").replace("_", " ").capitalize(),
                    "longitud": _numero(dimensiones[0]) if dimensiones else "—",
                    "ancho": _numero(dimensiones[1]) if dimensiones else "—",
                    "diametro_equivalente_2d": _numero(_diametro_equivalente_2d(particula)),
                    "volumen_estimado": "—",  # Ausencia de hipótesis geométrica validada por muestra.
                })

    total = len(filas)
    distribucion = [
        {"forma": forma, "total": cantidad, "porcentaje": round(cantidad * 100 / total, 1)}
        for forma, cantidad in sorted(formas.items(), key=lambda item: (-item[1], item[0]))
    ]
    colores_resumen = [
        {"color": color, "total": cantidad}
        for color, cantidad in sorted(colores.items(), key=lambda item: (-item[1], item[0]))
    ]
    total_revision = sum(fila["confianza_baja"] for fila in filas)
    total_completadas = sum(item.estado == "COMPLETADO" for item in analisis)
    total_fallidas = sum(item.estado == "ERROR" for item in analisis)
    sin_finalizar = len(analisis) - total_completadas - total_fallidas
    coordenadas = (
        f"{_numero(muestra.latitud, 6)} / {_numero(muestra.longitud, 6)}"
        if muestra.latitud is not None and muestra.longitud is not None else None
    )
    return {
        "dataset_id": analisis[0].fk_dataset_id,
        "dataset_nombre": (
            analisis[0].fk_dataset.nombre
            if analisis[0].fk_dataset_id else None
        ),
        "codigo": muestra.codigo,
        "id_muestra": muestra.pk,
        "punto": muestra.punto_monitoreo,
        "coordenadas": coordenadas,
        "fecha_colecta": _fecha(muestra.fecha_colecta),
        "observaciones": muestra.observaciones,
        "fecha_emision": _fecha(timezone.now(), hora=True),
        "imagenes": imagenes,
        "filas": filas,
        "filas_casillas": filas_casillas,
        "filas_particulas_casillas": filas_particulas_casillas,
        "total_casillas": len(filas_casillas),
        "distribucion": distribucion,
        "total_imagenes": len(imagenes),
        "imagenes_completadas": total_completadas,
        "imagenes_fallidas": total_fallidas,
        "imagenes_pendientes": sin_finalizar,
        "total_particulas": total,
        "confianza_mediana": _numero(median(confianzas), 2) if confianzas else "—",
        "area_mediana": _numero(median(areas)) if areas else "—",
        "requieren_revision": total_revision,
        "modelos": ", ".join(sorted(modelos)),
        "canales": ", ".join(sorted(canales)),
        "sin_calibracion": sin_calibracion,
        "total_mascaras": total_mascaras,
        "colores_resumen": colores_resumen,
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
