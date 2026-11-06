"""Adaptador de inferencia del modelo YOLO11 de microplásticos."""

from __future__ import annotations

import colorsys
import hashlib
import io
import math
import threading
from pathlib import Path
from typing import Any

import numpy as np
from django.conf import settings
from PIL import Image

from .clases_yolo import clase_forma_yolo


class ModeloNoDisponibleError(RuntimeError):
    """El modelo no existe, está dañado o no pudo ejecutar la inferencia."""


class ServicioYOLO:
    """Carga el modelo una sola vez y serializa las detecciones para la API."""

    def __init__(self) -> None:
        self._modelo = None
        self._huella: str | None = None
        self._firma_checkpoint: str | None = None
        self._version: str | None = None
        self._carga_lock = threading.Lock()
        self._inferencia_lock = threading.Lock()

    def _calcular_huella(self, ruta: Path) -> str:
        digest = hashlib.sha256()
        with ruta.open("rb") as archivo:
            for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
                digest.update(bloque)
        return digest.hexdigest()

    @staticmethod
    def _checkpoint_activo():
        from ..models import Entrenamiento

        activo = Entrenamiento.objects.filter(activo=True).order_by("-fecha_inicio").first()
        if activo and activo.ruta_modelo:
            return Path(activo.ruta_modelo.path), activo.version, f"activado:{activo.pk}", ""
        return Path(settings.MODEL_PATH), settings.MODEL_VERSION, "predeterminado", settings.MODEL_SHA256.strip().lower()

    def _cargar(self):
        ruta, version, firma, huella_esperada = self._checkpoint_activo()
        if self._modelo is not None and self._firma_checkpoint == firma:
            return self._modelo

        with self._carga_lock:
            if self._modelo is not None and self._firma_checkpoint == firma:
                return self._modelo
            if not ruta.is_absolute():
                ruta = Path(settings.BASE_DIR) / ruta
            if not ruta.is_file():
                raise ModeloNoDisponibleError(
                    f"No se encontró el modelo de IA en {ruta}."
                )

            self._huella = self._calcular_huella(ruta)
            if huella_esperada and self._huella != huella_esperada:
                raise ModeloNoDisponibleError(
                    "La huella SHA-256 del modelo no coincide con la configurada."
                )

            try:
                from ultralytics import YOLO

                modelo = YOLO(str(ruta))
            except Exception as exc:
                raise ModeloNoDisponibleError(
                    "No fue posible cargar el modelo YOLO configurado."
                ) from exc
            self._modelo = modelo
            self._firma_checkpoint = firma
            self._version = version

        return self._modelo

    def recargar(self) -> None:
        """Invalida la instancia actual después de activar otros pesos."""
        with self._inferencia_lock:
            with self._carga_lock:
                self._modelo = None
                self._huella = None
                self._firma_checkpoint = None
                self._version = None

    @staticmethod
    def _color_dominante(imagen: Image.Image, caja: list[float]) -> tuple[str, list[int]]:
        x1, y1, x2, y2 = (round(valor) for valor in caja)
        recorte = imagen.crop((x1, y1, x2, y2)).convert("RGB")
        if recorte.width == 0 or recorte.height == 0:
            return "INDETERMINADO", [0, 0, 0]

        recorte.thumbnail((64, 64))
        rgb = [round(float(valor)) for valor in np.asarray(recorte).mean(axis=(0, 1))]
        rojo, verde, azul = rgb
        maximo, minimo = max(rgb), min(rgb)

        if maximo - minimo < 24:
            if maximo < 60:
                return "NEGRO", rgb
            if minimo > 195:
                return "BLANCO", rgb
            return "GRIS", rgb
        hue, _, _ = colorsys.rgb_to_hsv(rojo / 255, verde / 255, azul / 255)
        angulo = hue * 360
        if angulo < 15 or angulo >= 345:
            return "ROJO", rgb
        if angulo < 70:
            return "AMARILLO", rgb
        if angulo < 165:
            return "VERDE", rgb
        if angulo < 195:
            return "CIAN", rgb
        if angulo < 260:
            return "AZUL", rgb
        return "MAGENTA", rgb

    def analizar(self, ruta_imagen: str | Path) -> dict[str, Any]:
        modelo = self._cargar()
        ruta = Path(ruta_imagen)

        try:
            with self._inferencia_lock:
                resultados = modelo.predict(
                    source=str(ruta),
                    conf=settings.MODEL_CONFIDENCE,
                    imgsz=settings.MODEL_IMAGE_SIZE,
                    device=settings.MODEL_DEVICE,
                    verbose=False,
                )
            resultado = resultados[0]
            with Image.open(ruta) as imagen:
                imagen_original = imagen.convert("RGB")
        except ModeloNoDisponibleError:
            raise
        except Exception as exc:
            raise ModeloNoDisponibleError(
                "El modelo no pudo procesar la imagen enviada."
            ) from exc

        escala = settings.UM_POR_PIXEL
        detecciones: list[dict[str, Any]] = []
        cajas = resultado.boxes
        if cajas is not None and len(cajas) > 0:
            coordenadas = cajas.xyxy.detach().cpu().tolist()
            confianzas = cajas.conf.detach().cpu().tolist()
            clases = cajas.cls.detach().cpu().tolist()

            for indice, (caja, confianza, clase_id) in enumerate(
                zip(coordenadas, confianzas, clases, strict=True), start=1
            ):
                caja = [round(float(valor), 2) for valor in caja]
                x1, y1, x2, y2 = caja
                ancho = max(x2 - x1, 0.0)
                alto = max(y2 - y1, 0.0)
                area_px = ancho * alto
                perimetro_px = 2 * (ancho + alto)
                if area_px <= 0 or perimetro_px <= 0:
                    continue

                etiqueta_original = str(resultado.names[int(clase_id)])
                nombre_clase = clase_forma_yolo(etiqueta_original)
                if nombre_clase is None:
                    raise ModeloNoDisponibleError(
                        f"Etiqueta incompatible con el reporte de formas: {etiqueta_original!r}."
                    )
                color, rgb = self._color_dominante(imagen_original, caja)
                circularidad = min(
                    1.0, 4 * math.pi * area_px / (perimetro_px**2)
                )
                detecciones.append(
                    {
                        "id": indice,
                        "clase": nombre_clase,
                        "clase_id": int(clase_id),
                        "confianza": round(float(confianza), 4),
                        "bbox_xyxy": caja,
                        "area_um2": round(area_px * escala**2, 2),
                        "perimetro_um": round(perimetro_px * escala, 2),
                        "circularidad": round(circularidad, 4),
                        "convexidad": 1.0,
                        "color": color,
                        "color_rgb": rgb,
                    }
                )

        resumen = {
            "total": len(detecciones),
            "fibra": sum(item["clase"] == "fibra" for item in detecciones),
            "fragmento": sum(item["clase"] == "fragmento" for item in detecciones),
            "confianza_media": round(
                sum(item["confianza"] for item in detecciones) / len(detecciones), 4
            )
            if detecciones
            else 0.0,
        }

        imagen_anotada = io.BytesIO()
        anotacion_rgb = resultado.plot()[..., ::-1]
        Image.fromarray(anotacion_rgb).save(imagen_anotada, format="JPEG", quality=90)

        return {
            "detecciones": detecciones,
            "resumen": resumen,
            "imagen_anotada": imagen_anotada.getvalue(),
            "modelo_version": self._version or settings.MODEL_VERSION,
            "modelo_sha256": self._huella,
        }


servicio_yolo = ServicioYOLO()
