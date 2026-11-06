"""Catálogo de checkpoints YOLO ya entrenados y selección global persistente.

El modelo predeterminado utiliza siempre MODEL_PATH. Importar un .pt crea un
registro Entrenamiento de origen IMPORTADO sin Dataset ni ejecución de train().
"""

import logging
import re
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from ..models import ConfiguracionModelos, Entrenamiento

logger = logging.getLogger(__name__)
IDENTIFICADOR_PREDETERMINADO = "predeterminado"
ID_IMPORTADO = re.compile(r"^importado-([1-9][0-9]*)$")


def _ruta_predeterminada() -> Path:
    ruta = Path(settings.MODEL_PATH)
    return ruta if ruta.is_absolute() else Path(settings.BASE_DIR) / ruta


def configuracion_actual() -> ConfiguracionModelos:
    """Compatibilidad con instalaciones que todavía no tienen el singleton."""
    configuracion = ConfiguracionModelos.objects.filter(pk=1).first()
    if configuracion is not None:
        return configuracion
    configuracion, _ = ConfiguracionModelos.objects.get_or_create(
        pk=1,
        defaults={
            "predeterminado_activo": not Entrenamiento.objects.filter(activo=True).exists(),
        },
    )
    return configuracion


def _configuracion_bloqueada() -> ConfiguracionModelos:
    # Siempre adquirir primero este lock, para serializar cambios de selección.
    configuracion_actual()
    return ConfiguracionModelos.objects.select_for_update().get(pk=1)


def version_predeterminada(configuracion) -> str:
    return configuracion.version_predeterminada or settings.MODEL_VERSION


def nombre_predeterminado(configuracion) -> str:
    return configuracion.nombre_predeterminado or "Modelo predeterminado"


def nombre_importado(entrenamiento) -> str:
    return entrenamiento.nombre or f"Modelo {entrenamiento.version}"


def modelos_disponibles():
    """Incluye checkpoints completados importados y entrenados históricos."""
    return (
        Entrenamiento.objects.filter(estado="COMPLETADO")
        .exclude(ruta_modelo__isnull=True)
        .exclude(ruta_modelo="")
        .select_related("fk_dataset")
        .order_by("-fecha_inicio", "-pk")
    )


def modelo_por_id(modelo_id: str):
    """Devuelve (tipo, instancia|None), o 404 sin revelar rutas arbitrarias."""
    if modelo_id == IDENTIFICADOR_PREDETERMINADO:
        return "predeterminado", None
    coincidencia = ID_IMPORTADO.fullmatch(str(modelo_id))
    if coincidencia is None:
        raise Http404("Modelo no encontrado.")
    modelo = modelos_disponibles().filter(pk=int(coincidencia.group(1))).first()
    if modelo is None:
        raise Http404("Modelo no encontrado.")
    return "importado", modelo


def checkpoint_activo():
    """Selección resuelta desde PostgreSQL en cada análisis del worker Celery.

    La firma de selección se compara en el worker con su modelo ya cargado;
    una activación distinta fuerza la recarga sin reiniciar el proceso.
    """
    configuracion_actual()
    with transaction.atomic():
        # Evita mezclar la configuración anterior con el registro activo nuevo
        # cuando varios servidores cambian el checkpoint al mismo tiempo.
        configuracion = ConfiguracionModelos.objects.select_for_update().get(pk=1)
        if not configuracion.predeterminado_activo:
            activo = Entrenamiento.objects.filter(activo=True).order_by(
                "-fecha_inicio", "-pk"
            ).first()
            if activo is not None:
                if not activo.ruta_modelo:
                    raise ValueError("El modelo seleccionado no tiene un archivo .pt asociado.")
                return Path(activo.ruta_modelo.path), activo.version, f"activado:{activo.pk}", ""

        return (
            _ruta_predeterminada(),
            version_predeterminada(configuracion),
            f"predeterminado:{configuracion.revision}",
            settings.MODEL_SHA256.strip().lower(),
        )


def _disponible_archivo(archivo) -> bool:
    if not archivo:
        return False
    try:
        return archivo.storage.exists(archivo.name)
    except (OSError, ValueError, NotImplementedError):
        logger.warning("No se pudo verificar el archivo de un modelo", exc_info=True)
        return False


def metadata_modelo(modelo_id, *, configuracion=None, entrenamiento=None) -> dict:
    configuracion = configuracion or configuracion_actual()
    if modelo_id == IDENTIFICADOR_PREDETERMINADO:
        ruta = _ruta_predeterminada()
        return {
            "id": IDENTIFICADOR_PREDETERMINADO,
            "nombre": nombre_predeterminado(configuracion),
            "version": version_predeterminada(configuracion),
            "origen": "PREDETERMINADO",
            "activo": configuracion.predeterminado_activo,
            "disponible": ruta.is_file(),
            "archivo": ruta.name,
            "id_entrenamiento": None,
            "dataset": None,
            "estado": "COMPLETADO" if ruta.is_file() else "NO_DISPONIBLE",
            "fecha_creacion": None,
        }

    entrenamiento = entrenamiento or modelo_por_id(modelo_id)[1]
    return {
        "id": f"importado-{entrenamiento.pk}",
        "nombre": nombre_importado(entrenamiento),
        "version": entrenamiento.version,
        "origen": entrenamiento.origen,
        "activo": not configuracion.predeterminado_activo and entrenamiento.activo,
        "disponible": _disponible_archivo(entrenamiento.ruta_modelo),
        "archivo": Path(entrenamiento.ruta_modelo.name).name,
        "id_entrenamiento": entrenamiento.pk,
        "dataset": entrenamiento.fk_dataset_id,
        "estado": entrenamiento.estado,
        "fecha_creacion": entrenamiento.fecha_inicio.isoformat(),
    }


def catalogo_modelos() -> list[dict]:
    configuracion_actual()
    with transaction.atomic():
        configuracion = ConfiguracionModelos.objects.select_for_update().get(pk=1)
        disponibles = list(modelos_disponibles())
    return [
        metadata_modelo(IDENTIFICADOR_PREDETERMINADO, configuracion=configuracion),
        *(
            metadata_modelo(f"importado-{modelo.pk}", configuracion=configuracion, entrenamiento=modelo)
            for modelo in disponibles
        ),
    ]


def modelo_en_uso():
    configuracion_actual()
    with transaction.atomic():
        configuracion = ConfiguracionModelos.objects.select_for_update().get(pk=1)
        if not configuracion.predeterminado_activo:
            activo = modelos_disponibles().filter(activo=True).first()
            if activo:
                return metadata_modelo(
                    f"importado-{activo.pk}", configuracion=configuracion, entrenamiento=activo
                ), activo
    return metadata_modelo(IDENTIFICADOR_PREDETERMINADO, configuracion=configuracion), None


def _verificar_modelo(ruta: Path):
    if not ruta.is_file():
        raise ValueError("No existe el archivo .pt del modelo en el servidor.")
    try:
        from .entrenamiento import comprobar_modelo

        comprobar_modelo(ruta)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("No se pudo abrir el modelo; comprueba su compatibilidad YOLO.") from exc


def activar_modelo(modelo_id: str) -> dict:
    """Selecciona pesos sin borrar archivos. La fila singleton es el lock global."""
    tipo, candidato = modelo_por_id(modelo_id)
    ruta = _ruta_predeterminada() if tipo == "predeterminado" else Path(candidato.ruta_modelo.path)
    _verificar_modelo(ruta)

    with transaction.atomic():
        configuracion = _configuracion_bloqueada()
        if tipo == "predeterminado":
            Entrenamiento.objects.filter(activo=True).update(activo=False)
            configuracion.predeterminado_activo = True
        else:
            candidato = Entrenamiento.objects.select_for_update().get(pk=candidato.pk)
            if candidato.estado != "COMPLETADO" or not candidato.ruta_modelo:
                raise ValueError("Solo se pueden activar modelos completados con pesos disponibles.")
            Entrenamiento.objects.filter(activo=True).update(activo=False)
            Entrenamiento.objects.filter(pk=candidato.pk).update(activo=True)
            configuracion.predeterminado_activo = False
        configuracion.revision = uuid4()
        configuracion.save(update_fields=["predeterminado_activo", "revision"])

    # Optimización para este proceso Gunicorn; otros workers consultan la BD
    # al comenzar su siguiente análisis y comparan la firma del checkpoint.
    from .inferencia import servicio_yolo

    servicio_yolo.recargar()
    return metadata_modelo(modelo_id)


def editar_modelo(modelo_id: str, cambios: dict) -> dict:
    """Edita metadatos sin renombrar archivos ni reescribir análisis históricos."""
    tipo, modelo = modelo_por_id(modelo_id)
    with transaction.atomic():
        configuracion = _configuracion_bloqueada()
        version = cambios.get("version")
        if version is not None:
            duplicados = Entrenamiento.objects.filter(version__iexact=version)
            if modelo is not None:
                duplicados = duplicados.exclude(pk=modelo.pk)
            if duplicados.exists():
                raise ValueError("Ya existe otro modelo con esa versión.")
            if tipo != "predeterminado" and version.casefold() == version_predeterminada(configuracion).casefold():
                raise ValueError("La versión ya pertenece al modelo predeterminado.")

        if tipo == "predeterminado":
            campos = []
            if "nombre" in cambios:
                configuracion.nombre_predeterminado = cambios["nombre"]
                campos.append("nombre_predeterminado")
            if version is not None:
                configuracion.version_predeterminada = version
                campos.append("version_predeterminada")
            configuracion.revision = uuid4()
            configuracion.save(update_fields=[*campos, "revision"])
        else:
            # La selección y los metadatos se escriben bajo el mismo lock.
            modelo = Entrenamiento.objects.select_for_update().get(pk=modelo.pk)
            campos = []
            for campo in ("nombre", "version"):
                if campo in cambios:
                    setattr(modelo, campo, cambios[campo])
                    campos.append(campo)
            modelo.save(update_fields=campos)

    # El proceso que atiende la petición recarga; Celery compara version/firma
    # desde PostgreSQL y no necesita recibir señales de este proceso.
    from .inferencia import servicio_yolo

    servicio_yolo.recargar()
    return metadata_modelo(modelo_id)


def registrar_modelo_importado(*, usuario, archivo, nombre: str, version: str) -> Entrenamiento:
    """Registra un .pt existente sin dataset, serializando versiones simultáneas."""
    with transaction.atomic():
        configuracion = _configuracion_bloqueada()
        if version.casefold() == version_predeterminada(configuracion).casefold():
            raise ValueError("Esa versión ya pertenece al modelo predeterminado.")
        if Entrenamiento.objects.filter(version__iexact=version).exists():
            raise ValueError("Ya existe un modelo con esa versión.")
        return Entrenamiento.objects.create(
            fk_usuario=usuario,
            fk_dataset=None,
            origen="IMPORTADO",
            nombre=nombre,
            version=version,
            estado="COMPLETADO",
            epocas_totales=0,
            epoca_actual=0,
            ruta_modelo=archivo,
            fecha_fin=timezone.now(),
        )
