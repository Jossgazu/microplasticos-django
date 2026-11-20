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


def indice_casilla_particula(bbox_particula, casillas):
    """Asocia por centro contenido o, alternativamente, por área de solape.

    Un centro dentro de varias casillas prioriza la casilla más pequeña y la
    mayor confianza. Si el centro queda fuera pero la caja cruza una casilla,
    usa el mayor porcentaje de intersección con la partícula. Un empate se
    resuelve por área, confianza e índice. Sin solape, devuelve None.
    """
    if not isinstance(bbox_particula, (list, tuple)) or len(bbox_particula) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(valor) for valor in bbox_particula)
    except (ValueError, TypeError):
        return None
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)) or x2 <= x1 or y2 <= y1:
        return None
    centro_x, centro_y = (x1 + x2) / 2, (y1 + y2) / 2
    candidatas = []
    solapadas = []
    for casilla in casillas:
        izquierda, arriba, derecha, abajo = casilla['bbox_xyxy']
        area = (derecha - izquierda) * (abajo - arriba)
        if izquierda <= centro_x <= derecha and arriba <= centro_y <= abajo:
            candidatas.append((area, -casilla['confianza'], casilla['indice']))
        interseccion = (
            max(0, min(x2, derecha) - max(x1, izquierda))
            * max(0, min(y2, abajo) - max(y1, arriba))
        )
        if interseccion > 0:
            solapadas.append((-interseccion, area, -casilla['confianza'], casilla['indice']))
    if candidatas:
        return min(candidatas)[2]
    return min(solapadas)[3] if solapadas else None


servicio_casillas = ServicioCasillas()
