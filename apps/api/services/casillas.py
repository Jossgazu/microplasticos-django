"""Inferencia auxiliar de casillas, independiente de la clasificación de partículas.

Un .pt de PyTorch puede ejecutar código durante la carga. Por eso este servicio
exige procedencia aprobada explícitamente y una huella SHA-256 configurada
antes de importar el modelo mediante Ultralytics.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import threading
from collections import Counter
from pathlib import Path

from django.conf import settings
from PIL import Image


class ModeloCasillasNoDisponibleError(RuntimeError):
    """Configuración o ejecución inválida del detector auxiliar."""


class ServicioCasillas:
    """El modelo de casillas permanece fijo aunque cambie el YOLO principal."""

    def __init__(self):
        self._modelo = None
        self._firma = None
        self._lock = threading.RLock()

    def _cargar(self):
        if not settings.BOXES_MODEL_ENABLED:
            return None
        if not settings.BOXES_MODEL_TRUSTED:
            raise ModeloCasillasNoDisponibleError(
                'El checkpoint auxiliar requiere autorización explícita para su carga.'
            )

        ruta_configurada = str(settings.BOXES_MODEL_PATH).strip()
        huella_esperada = str(settings.BOXES_MODEL_SHA256).strip().lower()
        if not ruta_configurada or not re.fullmatch(r'[0-9a-f]{64}', huella_esperada):
            raise ModeloCasillasNoDisponibleError(
                'Configure un archivo .pt y su huella SHA-256 antes de activar casillas.'
            )
        ruta = Path(ruta_configurada)
        if ruta.suffix.lower() != '.pt':
            raise ModeloCasillasNoDisponibleError('El modelo auxiliar debe ser un archivo .pt.')
        if not ruta.is_absolute():
            ruta = Path(settings.BASE_DIR) / ruta
        if not ruta.is_file():
            raise ModeloCasillasNoDisponibleError('No se encontró el checkpoint de casillas.')

        stat = ruta.stat()
        firma = (str(ruta.resolve()), stat.st_size, stat.st_mtime_ns,
                 huella_esperada, settings.BOXES_MODEL_VERSION)
        with self._lock:
            if self._modelo is not None and firma == self._firma:
                return self._modelo

            digest = hashlib.sha256()
            with ruta.open('rb') as archivo:
                for bloque in iter(lambda: archivo.read(1024 * 1024), b''):
                    digest.update(bloque)
            if not hmac.compare_digest(digest.hexdigest(), huella_esperada):
                raise ModeloCasillasNoDisponibleError(
                    'La huella SHA-256 del checkpoint de casillas no coincide.'
                )

            try:
                from ultralytics import YOLO

                modelo = YOLO(str(ruta))
                if getattr(modelo, 'task', 'detect') not in ('detect', 'segment'):
                    raise ValueError('Modelo auxiliar incompatible con detección de cajas.')
                nombres = getattr(modelo, 'names', None)
                clases = list(nombres.values()) if isinstance(nombres, dict) else (
                    list(nombres) if isinstance(nombres, (list, tuple)) else []
                )
                if len(clases) != 1 or str(clases[0]).strip().casefold() != 'casilla':
                    raise ValueError('El modelo auxiliar debe tener únicamente la clase casilla.')
            except Exception as exc:
                raise ModeloCasillasNoDisponibleError(
                    'No fue posible cargar el modelo de casillas aprobado.'
                ) from exc
            self._modelo = modelo
            self._firma = firma
            return modelo

    def analizar(self, ruta_imagen: str | Path):
        if not settings.BOXES_MODEL_ENABLED:
            return {
                'casillas': [], 'estado_casillas': 'NO_CONFIGURADO',
                'modelo_casillas_version': '',
            }

        # La inferencia principal termina antes de que se invoque este método.
        # El lock también serializa el predict de este modelo entre hilos.
        with self._lock:
            modelo = self._cargar()
            try:
                resultados = modelo.predict(
                    source=str(ruta_imagen),
                    conf=settings.BOXES_MODEL_CONFIDENCE,
                    imgsz=settings.BOXES_MODEL_IMAGE_SIZE,
                    device=settings.BOXES_MODEL_DEVICE,
                    verbose=False,
                )
                resultado = resultados[0]
                with Image.open(ruta_imagen) as imagen:
                    ancho, alto = imagen.size
            except Exception as exc:
                raise ModeloCasillasNoDisponibleError(
                    'El detector de casillas no pudo procesar la imagen.'
                ) from exc

        casillas = []
        cajas = getattr(resultado, 'boxes', None)
        if cajas is not None and len(cajas) > 0:
            coordenadas = cajas.xyxy.detach().cpu().tolist()
            confianzas = cajas.conf.detach().cpu().tolist()
            for caja, confianza in zip(coordenadas, confianzas, strict=True):
                if len(caja) != 4:
                    continue
                valores = [float(valor) for valor in caja]
                probabilidad = float(confianza)
                if not all(math.isfinite(valor) for valor in (*valores, probabilidad)):
                    continue
                x1, y1, x2, y2 = valores
                x1, x2 = max(0, min(x1, ancho)), max(0, min(x2, ancho))
                y1, y2 = max(0, min(y1, alto)), max(0, min(y2, alto))
                if x2 <= x1 or y2 <= y1 or not 0 <= probabilidad <= 1:
                    continue
                casillas.append({
                    'bbox_xyxy': [round(v, 2) for v in (x1, y1, x2, y2)],
                    'confianza': round(probabilidad, 4),
                })

        # Orden estable e independiente del orden de detección del checkpoint.
        casillas.sort(key=lambda item: (
            item['bbox_xyxy'][1], item['bbox_xyxy'][0],
            item['bbox_xyxy'][3], item['bbox_xyxy'][2],
            -item['confianza'],
        ))
        for indice, casilla in enumerate(casillas, 1):
            casilla['indice'] = indice
            casilla['etiqueta'] = f'Casilla {indice}'
        return {
            'casillas': casillas,
            'estado_casillas': 'COMPLETADO' if casillas else 'SIN_DETECCIONES',
            'modelo_casillas_version': str(settings.BOXES_MODEL_VERSION)[:30],
        }


def _area_poligono(vertices):
    """Área 2D por fórmula del cordón; independiente del orden de vértices."""
    return abs(sum(
        x1 * y2 - x2 * y1
        for (x1, y1), (x2, y2) in zip(vertices, vertices[1:] + vertices[:1])
    )) / 2


def _recortar_poligono_caja(vertices, caja):
    """Sutherland–Hodgman: recorta el contorno contra el bbox de una casilla."""
    izquierda, arriba, derecha, abajo = caja
    resultado = vertices
    # Cada borde se expresa con una prueba de pertenencia y su intersección.
    for eje, limite, mayor in (
        (0, izquierda, True), (0, derecha, False),
        (1, arriba, True), (1, abajo, False),
    ):
        entrada = resultado
        if not entrada:
            return []
        resultado = []

        def dentro(punto):
            return punto[eje] >= limite if mayor else punto[eje] <= limite

        def cruce(origen, destino):
            delta = destino[eje] - origen[eje]
            factor = (limite - origen[eje]) / delta
            return (
                origen[0] + factor * (destino[0] - origen[0]),
                origen[1] + factor * (destino[1] - origen[1]),
            )

        anterior = entrada[-1]
        estaba_dentro = dentro(anterior)
        for actual in entrada:
            ahora_dentro = dentro(actual)
            if estaba_dentro != ahora_dentro:
                resultado.append(cruce(anterior, actual))
            if ahora_dentro:
                resultado.append(actual)
            anterior, estaba_dentro = actual, ahora_dentro
    return resultado


def _poligono_valido(segmentacion_xy):
    """Conserva el contorno segmentado cuando es usable, o usa el bbox como respaldo."""
    if not isinstance(segmentacion_xy, (list, tuple)) or len(segmentacion_xy) < 3:
        return None
    try:
        vertices = [(float(x), float(y)) for x, y in segmentacion_xy]
    except (ValueError, TypeError):
        return None
    if not all(math.isfinite(coordenada) for punto in vertices for coordenada in punto):
        return None
    return vertices if _area_poligono(vertices) > 0 else None


def indice_casilla_particula(bbox_particula, casillas, segmentacion_xy=None):
    """Cuenta una partícula en una casilla sólo si >=50 % de su cuerpo cae dentro.

    Usa área de la segmentación si hay contorno válido, y en caso contrario
    área del bbox de partícula. No basta con que el centro caiga dentro:
    si más de la mitad está fuera, NO se asigna ni cuenta en esa casilla.
    En solapes entre casillas, escoge mayor porcentaje interior; empata por
    menor área de casilla, mayor confianza e índice estable.
    """
    if not isinstance(bbox_particula, (list, tuple)) or len(bbox_particula) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(valor) for valor in bbox_particula)
    except (ValueError, TypeError):
        return None
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)) or x2 <= x1 or y2 <= y1:
        return None
    area_particula = (x2 - x1) * (y2 - y1)
    vertices = _poligono_valido(segmentacion_xy)
    if vertices is not None:
        area_particula = _area_poligono(vertices)
    candidatas = []
    for casilla in casillas:
        try:
            izquierda, arriba, derecha, abajo = (float(v) for v in casilla['bbox_xyxy'])
            confianza = float(casilla['confianza'])
            indice = int(casilla['indice'])
        except (KeyError, ValueError, TypeError):
            continue
        if not all(math.isfinite(v) for v in (izquierda, arriba, derecha, abajo, confianza)):
            continue
        if derecha <= izquierda or abajo <= arriba:
            continue
        area = (derecha - izquierda) * (abajo - arriba)
        if vertices is not None:
            interseccion = _area_poligono(_recortar_poligono_caja(
                vertices, (izquierda, arriba, derecha, abajo),
            ))
        else:
            interseccion = (
                max(0, min(x2, derecha) - max(x1, izquierda))
                * max(0, min(y2, abajo) - max(y1, arriba))
            )
        fraccion_dentro = interseccion / area_particula
        # Exactamente el 50 % cuenta. Tolerancia pequeña por precisión decimal.
        if fraccion_dentro >= 0.5 - 1e-9:
            candidatas.append((-fraccion_dentro, area, -confianza, indice))
    return min(candidatas)[3] if candidatas else None


def asociaciones_casillas_vigentes(particulas, casillas):
    """Revalida las asociaciones al leer, sin reescribir datos históricos.

    Los análisis guardados antes de la regla del 50 % pueden contener enlaces
    creados por la posición del centro o por cualquier solapamiento. La API,
    el PDF y el CSV deben usar el criterio actual incluso en esos informes.
    El total de detecciones del modelo principal permanece intacto.
    """
    cajas = [{
        'indice': casilla.indice,
        'bbox_xyxy': casilla.bbox_xyxy,
        'confianza': casilla.confianza,
    } for casilla in casillas]
    ids_por_indice = {casilla.indice: casilla.pk for casilla in casillas}
    asignaciones = {}
    conteos = Counter()
    for particula in particulas:
        indice = indice_casilla_particula(
            particula.bbox_xyxy, cajas, particula.segmentacion_xy,
        )
        casilla_id = ids_por_indice.get(indice)
        asignaciones[particula.pk] = casilla_id
        if casilla_id is not None:
            conteos[casilla_id] += 1
    return asignaciones, conteos


servicio_casillas = ServicioCasillas()
