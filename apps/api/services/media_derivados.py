"""Derivados privados regenerables; no modifica los archivos de análisis."""

import hashlib
import io
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import Http404
from PIL import Image

from ..models import Analisis
from ..private_media import TIPOS_ARCHIVO, _archivo_seguro

logger = logging.getLogger(__name__)
TAMANOS = {"thumb": 480, "preview": 1600}
MAX_PIXELES = 60_000_000
PREFIJO = "analisis/derivados/"
VERSION = "v1"
# Acota el backfill repetido incluso si la galería solicita ambas variantes.
TIEMPO_COLA = 300
EXPIRACION_TAREA = 240


def _directorio(id_analisis):
    raiz = Path(settings.MEDIA_ROOT).resolve()
    ruta = raiz / PREFIJO / str(int(id_analisis))
    if ruta.resolve() != ruta:
        raise Http404
    return ruta


def fuente(analisis, tipo):
    campo, prefijo = TIPOS_ARCHIVO[tipo]
    archivo = getattr(analisis, campo)
    nombre = _archivo_seguro(archivo, prefijo)
    ruta = Path(archivo.path)
    try:
        stat = ruta.stat()
    except OSError:
        raise Http404 from None
    huella = hashlib.sha256(
        f"{VERSION}:{nombre}:{stat.st_size}:{stat.st_mtime_ns}".encode()
    ).hexdigest()[:24]
    return ruta, huella


def _rutas(id_analisis, tipo, huella):
    carpeta = _directorio(id_analisis)
    base = f"{tipo}-{huella}"
    return carpeta / f"{base}.json", {
        variante: carpeta / f"{base}-{variante}.webp" for variante in TAMANOS
    }


def obtener_derivado(id_analisis, tipo, huella, variante):
    metadata, archivos = _rutas(id_analisis, tipo, huella)
    ruta = archivos[variante]
    try:
        if not ruta.is_file() or ruta.resolve() != ruta or metadata.resolve() != metadata:
            return None
        datos = json.loads(metadata.read_text(encoding="utf-8"))
        ancho, alto = datos["ancho"], datos["alto"]
        if type(ancho) is not int or type(alto) is not int or not (ancho > 0 and alto > 0):
            return None
        nombre = ruta.relative_to(Path(settings.MEDIA_ROOT).resolve()).as_posix()
        return ruta, nombre, ancho, alto
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _clave(id_analisis, tipo, huella):
    return f"media-derivada:{id_analisis}:{tipo}:{huella}"


def programar_derivados(id_analisis, tipo, huella):
    """Deduplicación compartida; nunca decodifica la imagen en el proceso web."""
    from ..tasks import generar_media_derivada

    clave = _clave(id_analisis, tipo, huella)
    try:
        if not cache.add(clave, True, timeout=TIEMPO_COLA):
            return
        generar_media_derivada.apply_async(
            args=[id_analisis, tipo, huella], expires=EXPIRACION_TAREA,
            retry=False, priority=9,
        )
    except Exception:
        # Redis o el broker no deben impedir acceder al original.
        logger.warning("No se pudo programar derivado de análisis %s", id_analisis, exc_info=True)


def programar_analisis(id_analisis):
    analisis = Analisis.objects.filter(pk=id_analisis).first()
    if analisis is None:
        return
    for tipo in TIPOS_ARCHIVO:
        try:
            _, huella = fuente(analisis, tipo)
            if any(obtener_derivado(id_analisis, tipo, huella, v) is None for v in TAMANOS):
                programar_derivados(id_analisis, tipo, huella)
        except (Http404, OSError):
            continue


def _escribir_atomico(ruta, contenido):
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(dir=ruta.parent, delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(contenido)
        # El volumen se comparte con Nginx, cuyo usuario no es el de Celery.
        temporal.chmod(0o644)
        os.replace(temporal, ruta)
    finally:
        if temporal is not None:
            temporal.unlink(missing_ok=True)


def generar_derivados(id_analisis, tipo, huella):
    """Genera las dos variantes una vez, con el mismo marco de píxeles que la fuente."""
    if tipo not in TIPOS_ARCHIVO:
        return False
    analisis = Analisis.objects.filter(pk=id_analisis).first()
    if analisis is None:
        return False
    try:
        ruta, actual = fuente(analisis, tipo)
        if actual != huella:
            return False
        if all(obtener_derivado(id_analisis, tipo, huella, v) for v in TAMANOS):
            return True
        with Image.open(ruta) as imagen:
            ancho, alto = imagen.size
            if ancho <= 0 or alto <= 0 or ancho * alto > MAX_PIXELES:
                return False
            # No rotar ni recortar: el overlay usa coordenadas del raster fuente.
            # No copiar EXIF u otros metadatos privados a los derivados.
            modo = "RGBA" if "A" in imagen.getbands() or "transparency" in imagen.info else "RGB"
            base = imagen.convert(modo)
            contenidos = {}
            try:
                for variante in ("preview", "thumb"):
                    base.thumbnail((TAMANOS[variante], TAMANOS[variante]), Image.Resampling.LANCZOS)
                    salida = io.BytesIO()
                    base.save(salida, format="WEBP", quality=88 if variante == "preview" else 82, method=4)
                    contenidos[variante] = salida.getvalue()
            finally:
                base.close()
        # El lock de fila impide publicar archivos tras el borrado del análisis.
        # La decodificación y compresión ya terminaron fuera de la transacción.
        with transaction.atomic():
            vigente = Analisis.objects.select_for_update().filter(pk=id_analisis).first()
            if vigente is None or fuente(vigente, tipo)[1] != huella:
                return False
            if all(obtener_derivado(id_analisis, tipo, huella, v) for v in TAMANOS):
                return True
            metadata, archivos = _rutas(id_analisis, tipo, huella)
            metadata.parent.mkdir(parents=True, exist_ok=True)
            for variante, contenido in contenidos.items():
                _escribir_atomico(archivos[variante], contenido)
            # El manifiesto es el marcador de publicación; va al final.
            _escribir_atomico(metadata, json.dumps({"ancho": ancho, "alto": alto}).encode())
            conservar = {metadata, *archivos.values()}
            for anterior in metadata.parent.glob(f"{tipo}-*"):
                if anterior not in conservar and anterior.is_file():
                    anterior.unlink(missing_ok=True)
        return True
    except (Http404, OSError, ValueError, Image.DecompressionBombError, ModuleNotFoundError):
        logger.warning("No se pudo generar derivado de análisis %s", id_analisis, exc_info=True)
        return False


def limpiar_derivados(id_analisis):
    try:
        ruta = _directorio(id_analisis)
        if ruta.is_dir():
            shutil.rmtree(ruta)
    except (Http404, OSError):
        logger.exception("No se pudo limpiar derivados del análisis %s", id_analisis)


def tiene_derivados(id_analisis):
    try:
        return _directorio(id_analisis).is_dir()
    except (Http404, OSError):
        return False
