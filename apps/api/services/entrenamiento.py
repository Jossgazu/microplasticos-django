"""Ejecución y activación de entrenamientos YOLO con estado persistente."""

from __future__ import annotations

import tempfile
import threading
import zipfile
from pathlib import Path, PurePosixPath

import yaml

from django.conf import settings
from django.core.files import File
from django.db import close_old_connections, transaction
from django.utils import timezone

from ..models import Entrenamiento


class DatasetInvalidoError(ValueError):
    pass


def validar_checkpoint(archivo) -> None:
    """Comprueba estructura y límites antes de almacenar pesos PyTorch.

    No deserializa el checkpoint: la importación no ejecuta código del archivo.
    Solo un administrador puede activarlo y debe usar pesos de procedencia confiable.
    """
    if not archivo.name.lower().endswith(".pt"):
        raise ValueError("Solo se permiten pesos YOLO en formato .pt.")
    if not 0 < archivo.size <= 150 * 1024 * 1024:
        raise ValueError("El modelo debe pesar entre 1 byte y 150 MB.")
    try:
        with zipfile.ZipFile(archivo) as contenido:
            miembros = contenido.infolist()
            if len(miembros) > 10000 or sum(info.file_size for info in miembros) > 1024**3:
                raise ValueError("El checkpoint contiene demasiados datos.")
            if not any(info.filename.endswith("/data.pkl") for info in miembros):
                raise ValueError("El archivo no tiene la estructura de un checkpoint PyTorch.")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("El archivo .pt no es un checkpoint PyTorch válido.") from exc
    finally:
        archivo.seek(0)


def comprobar_modelo(ruta: Path) -> None:
    """El archivo debe poder cargarse como detector YOLO con las clases admitidas."""
    from ultralytics import YOLO

    modelo = YOLO(str(ruta))
    if modelo.task != "detect":
        raise ValueError("Se necesita un modelo de detección YOLO, no de segmentación.")
    nombres = {str(nombre).lower().strip() for nombre in modelo.names.values()}
    if nombres != {"fibra", "fragmento"}:
        raise ValueError("El modelo debe detectar las clases 'fibra' y 'fragmento'.")


def inspeccionar_dataset(archivo) -> int:
    """Valida la estructura YOLO y devuelve el número de imágenes del ZIP."""
    if not archivo.name.lower().endswith(".zip"):
        raise DatasetInvalidoError("El dataset debe ser un archivo ZIP.")
    if not 0 < archivo.size <= 250 * 1024 * 1024:
        raise DatasetInvalidoError("El dataset no puede superar los 250 MB.")
    try:
        with zipfile.ZipFile(archivo) as contenido:
            entradas = contenido.infolist()
            if len(entradas) > 30000 or sum(item.file_size for item in entradas) > 2 * 1024**3:
                raise DatasetInvalidoError("El ZIP contiene demasiados archivos o datos descomprimidos.")
            nombres = [nombre for nombre in contenido.namelist() if not nombre.endswith("/")]
            archivos_yaml = [nombre for nombre in nombres if PurePosixPath(nombre).name in {"data.yaml", "data.yml"}]
            imagenes = [nombre for nombre in nombres if Path(nombre).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}]
            etiquetas = [nombre for nombre in nombres if "/labels/" in f"/{nombre}" and nombre.lower().endswith(".txt")]
            if not archivos_yaml:
                raise DatasetInvalidoError("El ZIP debe incluir data.yaml con la configuración YOLO.")
            if not imagenes:
                raise DatasetInvalidoError("El ZIP no contiene imágenes de entrenamiento.")
            if not etiquetas:
                raise DatasetInvalidoError("El ZIP no contiene etiquetas YOLO en carpetas labels/.")
            for info in entradas:
                nombre = info.filename.replace("\\", "/")
                destino = PurePosixPath(nombre)
                es_enlace = (info.external_attr >> 16) & 0o170000 == 0o120000
                if nombre.startswith(("/", "\\")) or ":" in destino.parts[0] or ".." in destino.parts or es_enlace:
                    raise DatasetInvalidoError("El ZIP contiene rutas inseguras.")
            try:
                datos = yaml.safe_load(contenido.read(archivos_yaml[0]))
            except (yaml.YAMLError, UnicodeDecodeError, ValueError) as exc:
                raise DatasetInvalidoError("El archivo data.yaml no es válido.") from exc
            if not isinstance(datos, dict) or not datos.get("train") or not datos.get("val") or not datos.get("names"):
                raise DatasetInvalidoError("data.yaml debe definir train, val y los nombres de clases.")
            if isinstance(datos["names"], dict):
                nombres_clase = {str(item).strip().lower() for item in datos["names"].values()}
            elif isinstance(datos["names"], list):
                nombres_clase = {str(item).strip().lower() for item in datos["names"]}
            else:
                nombres_clase = set()
            if nombres_clase != {"fibra", "fragmento"}:
                raise DatasetInvalidoError("El dataset debe utilizar las clases fibra y fragmento.")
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
    data_yaml = configuraciones[0]
    datos = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    datos.pop("download", None)
    # El ZIP puede incluir una ruta del equipo de quien entrenó. Sustituirla
    # por la carpeta temporal real evita que YOLO busque imágenes fuera del dataset.
    datos["path"] = str(data_yaml.parent.resolve())
    data_yaml.write_text(yaml.safe_dump(datos, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return data_yaml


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
    try:
        comprobar_modelo(Path(entrenamiento.ruta_modelo.path))
    except (OSError, RuntimeError, ImportError) as exc:
        raise ValueError("No se pudo abrir el modelo; comprueba que es compatible con YOLO11.") from exc

    # La selección queda en PostgreSQL, no solo en la memoria del worker.
    # El archivo queda en el volumen de medios y sobrevive a los despliegues.
    with transaction.atomic():
        Entrenamiento.objects.filter(activo=True).update(activo=False)
        Entrenamiento.objects.filter(pk=entrenamiento.pk).update(activo=True)
    entrenamiento.activo = True

    from .inferencia import servicio_yolo

    servicio_yolo.recargar()
