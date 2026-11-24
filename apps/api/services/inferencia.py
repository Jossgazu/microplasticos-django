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
from PIL import Image, ImageDraw, ImageFilter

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
        from .modelos import checkpoint_activo

        return checkpoint_activo()

    def _cargar(self):
        ruta, version, firma, huella_esperada = self._checkpoint_activo()
        if self._modelo is not None and self._firma_checkpoint == firma and self._version == version:
            return self._modelo

        with self._carga_lock:
            if self._modelo is not None and self._firma_checkpoint == firma and self._version == version:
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
    def _nombre_color(rgb: list[int] | None) -> str:
        """Categoría visual determinista; no representa composición química."""
        if rgb is None:
            return "INDETERMINADO"
        rojo, verde, azul = rgb
        maximo, minimo = max(rgb), min(rgb)

        if maximo < 45:
            return "NEGRO"
        if maximo - minimo < 24 or (maximo - minimo) / maximo < 0.12:
            if minimo > 195:
                return "BLANCO"
            return "GRIS"
        hue, _, _ = colorsys.rgb_to_hsv(rojo / 255, verde / 255, azul / 255)
        angulo = hue * 360
        # Marrón aparente: matiz cálido y luminosidad moderada/baja.
        # Transparencia no es deducible de un RGB promedio; requiere revisión.
        if 15 <= angulo < 50 and maximo < 185 and (maximo - minimo) / maximo >= 0.25:
            return "MARRON"
        if angulo < 15 or angulo >= 345:
            return "ROJO"
        if angulo < 70:
            return "AMARILLO"
        if angulo < 165:
            return "VERDE"
        if angulo < 195:
            return "CIAN"
        if angulo < 260:
            return "AZUL"
        return "MAGENTA"

    @staticmethod
    def _rgb_representativo(
        pixeles: np.ndarray, *, cobertura_minima: float = 0.55
    ) -> list[int] | None:
        """Mediana robusta; se abstiene si no domina un tono real.

        La mediana por canal resiste puntos de brillo/sombra minoritarios.
        Comprobar los píxeles próximos a ella evita crear un RGB intermedio
        artificial cuando hay dos colores distintos de peso similar.
        """
        valores = np.asarray(pixeles).reshape(-1, 3)
        if not len(valores):
            return None
        mediana = np.median(valores.astype(np.float32), axis=0)
        distancias = np.max(np.abs(valores.astype(np.float32) - mediana), axis=1)
        coincidentes = distancias <= 65
        if float(np.mean(coincidentes)) < cobertura_minima:
            return None
        rgb = np.rint(np.median(valores[coincidentes], axis=0)).astype(int)
        return rgb.clip(0, 255).tolist()

    @staticmethod
    def _color_dominante(
        imagen: Image.Image, caja: list[float]
    ) -> tuple[str, list[int] | None]:
        """Muestrea el centro de la caja sin asumir que el fondo es partícula."""
        if len(caja) != 4 or not all(math.isfinite(valor) for valor in caja):
            return "INDETERMINADO", None
        ancho_imagen, alto_imagen = imagen.size
        x1 = max(0, min(ancho_imagen, math.floor(caja[0])))
        y1 = max(0, min(alto_imagen, math.floor(caja[1])))
        x2 = max(0, min(ancho_imagen, math.ceil(caja[2])))
        y2 = max(0, min(alto_imagen, math.ceil(caja[3])))
        if x2 <= x1 or y2 <= y1:
            # Compatibilidad con llamadas históricas directas de caja vacía.
            return "INDETERMINADO", [0, 0, 0]

        recorte = imagen.crop((x1, y1, x2, y2)).convert("RGB")
        recorte.thumbnail((64, 64))
        matriz = np.asarray(recorte)
        alto, ancho = matriz.shape[:2]
        # El borde de un bbox suele incluir fondo, sobre todo en fibras.
        margen_x, margen_y = ancho // 4, alto // 4
        centro = matriz[margen_y:alto - margen_y, margen_x:ancho - margen_x]
        rgb = ServicioYOLO._rgb_representativo(centro, cobertura_minima=0.70)
        return ServicioYOLO._nombre_color(rgb), rgb

    @staticmethod
    def _datos_segmentacion(imagen: Image.Image, puntos) -> dict[str, Any] | None:
        """Mide exclusivamente píxeles dentro del polígono YOLO en la imagen RGB original.

        masks.xy de Ultralytics viene en coordenadas de la imagen original.
        El contorno completo define la máscara; se limita a 512 vértices sólo
        el JSON de visualización, para evitar respuestas excesivamente grandes.
        """
        if puntos is None:
            return None
        vertices = np.asarray(puntos, dtype=float)
        if vertices.ndim != 2 or vertices.shape[1] != 2 or len(vertices) < 3:
            return None
        if not np.isfinite(vertices).all():
            return None
        ancho, alto = imagen.size
        if ancho == 0 or alto == 0:
            return None
        vertices = np.clip(vertices, [0, 0], [ancho - 1, alto - 1])
        x0, y0 = np.floor(vertices.min(axis=0)).astype(int)
        x1, y1 = np.ceil(vertices.max(axis=0)).astype(int) + 1
        if x1 <= x0 or y1 <= y0:
            return None

        # Recortar antes de crear la máscara evita matrices de imagen completa
        # por cada partícula en micrografías de alta resolución.
        region = Image.new("L", (int(x1 - x0), int(y1 - y0)), 0)
        ImageDraw.Draw(region).polygon(
            [(float(x - x0), float(y - y0)) for x, y in vertices], fill=255
        )
        pixeles_mascara = np.asarray(region) > 0
        area_px = int(np.count_nonzero(pixeles_mascara))
        if area_px == 0:
            return None
        imagen_rgb = np.asarray(imagen.crop((int(x0), int(y0), int(x1), int(y1))).convert("RGB"))
        # En máscaras anchas se evita el píxel fronterizo, donde la óptica
        # mezcla color de partícula y fondo. En fibras delgadas se conserva
        # la máscara íntegra si la erosión elimina demasiado material.
        mascara_interior = np.asarray(region.filter(ImageFilter.MinFilter(3))) > 0
        pixeles_color = (
            mascara_interior
            if int(np.count_nonzero(mascara_interior)) >= max(4, math.ceil(area_px * 0.35))
            else pixeles_mascara
        )
        rgb = ServicioYOLO._rgb_representativo(imagen_rgb[pixeles_color])

        cerrados = np.concatenate((vertices, vertices[:1]), axis=0)
        perimetro_px = float(np.hypot(*np.diff(cerrados, axis=0).T).sum())
        if perimetro_px <= 0:
            return None

        # Los polígonos ya corresponden al original. El muestreo afecta sólo
        # a la representación SVG persistida, no al color ni al área medida.
        salto = max(1, math.ceil(len(vertices) / 512))
        contorno = [[round(float(x), 2), round(float(y), 2)] for x, y in vertices[::salto]]
        return {
            "segmentacion_xy": contorno,
            "color_rgb": rgb,
            "area_px": area_px,
            "perimetro_px": perimetro_px,
        }

    def analizar(self, ruta_imagen: str | Path) -> dict[str, Any]:
        ruta = Path(ruta_imagen)

        try:
            with self._inferencia_lock:
                # Mantiene el checkpoint y su versión juntos durante predict;
                # recargar() espera a que termine una inferencia en curso.
                modelo = self._cargar()
                version_usada = self._version
                huella_usada = self._huella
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
        mascaras = getattr(resultado, "masks", None)
        vertices_por_deteccion = getattr(mascaras, "xy", None) if mascaras is not None else None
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
                segmentacion = None
                if vertices_por_deteccion is not None and indice <= len(vertices_por_deteccion):
                    segmentacion = self._datos_segmentacion(
                        imagen_original, vertices_por_deteccion[indice - 1]
                    )
                if segmentacion:
                    area_px = segmentacion["area_px"]
                    perimetro_px = segmentacion["perimetro_px"]
                    rgb = segmentacion["color_rgb"]
                    color = self._nombre_color(rgb)
                else:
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
                        "fuente_color": "MASCARA" if segmentacion else "CAJA",
                        "segmentacion_xy": segmentacion["segmentacion_xy"] if segmentacion else None,
                        "escala_um_por_pixel": escala,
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
            "modelo_version": version_usada or settings.MODEL_VERSION,
            "modelo_sha256": huella_usada,
        }


servicio_yolo = ServicioYOLO()
