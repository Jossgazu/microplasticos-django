"""Ejecución y activación de entrenamientos YOLO con estado persistente."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.db import close_old_connections
from django.utils import timezone

from ..models import Entrenamiento


class DatasetInvalidoError(ValueError):
    pass


def inspeccionar_dataset(archivo) -> int:
    """Valida la estructura YOLO y devuelve el número de imágenes del ZIP."""
    if not archivo.name.lower().endswith(".zip"):
        raise DatasetInvalidoError("El dataset debe ser un archivo ZIP.")
    if archivo.size > 250 * 1024 * 1024:
        raise DatasetInvalidoError("El dataset no puede superar los 250 MB.")
    try:
        with zipfile.ZipFile(archivo) as contenido:
            nombres = [nombre for nombre in contenido.namelist() if not nombre.endswith("/")]
            yaml = [nombre for nombre in nombres if Path(nombre).name in {"data.yaml", "data.yml"}]
            imagenes = [nombre for nombre in nombres if Path(nombre).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}]
            if not yaml:
                raise DatasetInvalidoError("El ZIP debe incluir data.yaml con la configuración YOLO.")
            if not imagenes:
                raise DatasetInvalidoError("El ZIP no contiene imágenes de entrenamiento.")
            for info in contenido.infolist():
                destino = Path(info.filename)
                if destino.is_absolute() or ".." in destino.parts:
                    raise DatasetInvalidoError("El ZIP contiene rutas inseguras.")
            return len(imagenes)
    except zipfile.BadZipFile as exc:
        raise DatasetInvalidoError("El archivo ZIP está dañado.") from exc
    finally:
        archivo.seek(0)


def _extraer_dataset(entrenamiento: Entrenamiento, destino: Path) -> Path:
    with entrenamiento.fk_dataset.archivo.open("rb") as archivo:
        with zipfile.ZipFile(archivo) as contenido:
            contenido.extractall(destino)
    configuraciones = list(destino.rglob("data.yaml")) + list(destino.rglob("data.yml"))
    if not configuraciones:
        raise DatasetInvalidoError("No se encontró data.yaml después de extraer el dataset.")
    return configuraciones[0]


def _guardar_metricas(resultados) -> dict:
    datos = getattr(resultados, "results_dict", None) or {}
    return {str(clave): round(float(valor), 6) for clave, valor in datos.items()}


def ejecutar_entrenamiento(id_entrenamiento: int) -> None:
    close_old_connections()
    entrenamiento = Entrenamiento.objects.select_related("fk_dataset").get(pk=id_entrenamiento)
    entrenamiento.estado = "ENTRENANDO"
    entrenamiento.save(update_fields=["estado"])
    try:
        from ultralytics import YOLO

        with tempfile.TemporaryDirectory(prefix=f"mp-train-{id_entrenamiento}-") as temporal:
            directorio = Path(temporal)
            data_yaml = _extraer_dataset(entrenamiento, directorio / "dataset")
            modelo = YOLO(str(settings.MODEL_PATH))

            def al_terminar_epoca(trainer):
                Entrenamiento.objects.filter(pk=id_entrenamiento).update(
                    epoca_actual=min(int(trainer.epoch) + 1, entrenamiento.epocas_totales)
                )

            modelo.add_callback("on_train_epoch_end", al_terminar_epoca)
            resultados = modelo.train(
                data=str(data_yaml),
                epochs=entrenamiento.epocas_totales,
                imgsz=settings.MODEL_IMAGE_SIZE,
                device=settings.MODEL_DEVICE,
                project=str(directorio / "salida"),
                name="yolo",
                exist_ok=True,
            )
            mejor = Path(modelo.trainer.best)
            if not mejor.is_file():
                raise RuntimeError("El entrenamiento terminó sin generar best.pt.")
            with mejor.open("rb") as archivo:
                entrenamiento.ruta_modelo.save(f"{entrenamiento.version}-best.pt", File(archivo), save=False)
            entrenamiento.metricas = _guardar_metricas(resultados)
            entrenamiento.epoca_actual = entrenamiento.epocas_totales
            entrenamiento.estado = "COMPLETADO"
            entrenamiento.fecha_fin = timezone.now()
            entrenamiento.save()
    except Exception as exc:
        entrenamiento.estado = "ERROR"
        entrenamiento.error = str(exc)[:2000]
        entrenamiento.fecha_fin = timezone.now()
        entrenamiento.save(update_fields=["estado", "error", "fecha_fin"])
    finally:
        close_old_connections()


def iniciar_entrenamiento(entrenamiento: Entrenamiento) -> None:
    hilo = threading.Thread(
        target=ejecutar_entrenamiento,
        args=(entrenamiento.pk,),
        name=f"entrenamiento-{entrenamiento.pk}",
        daemon=True,
    )
    hilo.start()


def activar_entrenamiento(entrenamiento: Entrenamiento) -> None:
    if entrenamiento.estado != "COMPLETADO" or not entrenamiento.ruta_modelo:
        raise ValueError("Solo se puede activar un entrenamiento completado con pesos disponibles.")

    destino = Path(settings.MODEL_PATH)
    if not destino.is_absolute():
        destino = Path(settings.BASE_DIR) / destino
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".activacion.tmp")
    with entrenamiento.ruta_modelo.open("rb") as origen, temporal.open("wb") as salida:
        shutil.copyfileobj(origen, salida)
    os.replace(temporal, destino)

    huella = hashlib.sha256(destino.read_bytes()).hexdigest()
    Entrenamiento.objects.exclude(pk=entrenamiento.pk).update(activo=False)
    entrenamiento.activo = True
    entrenamiento.save(update_fields=["activo"])
    settings.MODEL_VERSION = entrenamiento.version
    settings.MODEL_SHA256 = huella

    from .inferencia import servicio_yolo

    servicio_yolo.recargar()
