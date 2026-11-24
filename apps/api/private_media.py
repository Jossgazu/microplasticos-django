"""Entrega de imágenes de análisis únicamente tras autenticar al propietario o admin.

Los nombres internos y las rutas de disco nunca forman parte de la URL pública.
"""

from mimetypes import guess_type
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    content_negotiation_class,
    permission_classes,
)
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import Analisis, Dataset, Entrenamiento

TIPOS_ARCHIVO = {
    "original": ("ruta_imagen_original", "analisis/originales/"),
    "anotada": ("ruta_imagen_segmentada", "analisis/segmentadas/"),
}


class PrivateFileContentNegotiation(DefaultContentNegotiation):
    """Evita un 406 por Accept:image/* antes de servir el archivo.

    Las respuestas de éxito son FileResponse/HttpResponse con el Content-Type
    real del archivo, y no se renderizan con DRF. Las respuestas de error
    (401/404) permanecen como JSON del renderizador estándar. La negociación
    no modifica ni omite los controles de autenticación/autorización.
    """

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


def _archivo_seguro(archivo, prefijo, extensiones=None):
    """Rechaza rutas fuera de MEDIA_ROOT, incluidas rutas corruptas heredadas."""
    nombre = archivo.name
    if not nombre or "\\" in nombre or "\x00" in nombre:
        raise Http404
    ruta = PurePosixPath(nombre)
    if (
        ruta.is_absolute()
        or ".." in ruta.parts
        or not nombre.startswith(prefijo)
        or not ruta.name
        or ruta.parts[0:2] != tuple(PurePosixPath(prefijo).parts)
        or ruta.suffix.lower() not in (
            extensiones if extensiones is not None else {".jpg", ".jpeg", ".png", ".webp"}
        )
    ):
        raise Http404

    try:
        raiz = Path(settings.MEDIA_ROOT).resolve()
        fisico = Path(archivo.path).resolve()
        if not fisico.is_relative_to(raiz) or not fisico.is_file():
            raise Http404
    except (OSError, ValueError, NotImplementedError):
        raise Http404 from None
    return nombre


def _es_admin(usuario):
    return bool(
        usuario.is_superuser
        or getattr(getattr(usuario, "fk_rol", None), "nombre", "") == "ADMINISTRADOR"
    )


def _entregar_archivo(request, archivo, nombre, nombre_descarga, *, adjunto=False,
                      acelerar=True, tipo_mime=None):
    tipo_mime = tipo_mime or guess_type(nombre)[0] or "application/octet-stream"
    if nombre.endswith(".pt"):
        tipo_mime = "application/octet-stream"
    if acelerar and request.META.get("HTTP_X_PRIVATE_MEDIA_ACCEL") == "1":
        respuesta = HttpResponse(content_type=tipo_mime)
        respuesta["X-Accel-Redirect"] = "/_private_media/" + quote(nombre, safe="/")
    else:
        try:
            respuesta = FileResponse(archivo.open("rb"), content_type=tipo_mime)
        except (OSError, ValueError):
            raise Http404 from None
    respuesta["Cache-Control"] = "private, no-store, max-age=0"
    respuesta["X-Content-Type-Options"] = "nosniff"
    disposition = "attachment" if adjunto else "inline"
    respuesta["Content-Disposition"] = f'{disposition}; filename="{nombre_descarga}"'
    return respuesta


@extend_schema(
    tags=["Análisis"],
    summary="Descargar una imagen de análisis del usuario autenticado",
    description="Entrega original o anotada exclusivamente al propietario o administrador.",
    responses={200: OpenApiTypes.BINARY, 401: None, 404: None},
)
@api_view(["GET"])
@authentication_classes([JWTAuthentication])
@permission_classes([IsAuthenticated])
@content_negotiation_class(PrivateFileContentNegotiation)
def analisis_private_media(request, id_analisis: int, tipo: str):
    """GET autenticado; oculta incluso la existencia de archivos ajenos."""
    if tipo not in TIPOS_ARCHIVO:
        raise Http404

    usuario = request.user
    es_admin = _es_admin(usuario)
    qs = Analisis.objects.select_related("fk_usuario", "fk_muestra")
    if not es_admin:
        qs = qs.filter(fk_usuario_id=usuario.pk, fk_muestra__fk_usuario_id=usuario.pk)
    analisis = qs.filter(pk=id_analisis).first()
    if analisis is None:
        raise Http404

    campo, prefijo = TIPOS_ARCHIVO[tipo]
    archivo = getattr(analisis, campo)
    nombre = _archivo_seguro(archivo, prefijo)

    return _entregar_archivo(
        request, archivo, nombre, f"analisis-{id_analisis}-{tipo}{Path(nombre).suffix}"
    )


@extend_schema(
    tags=["Administración"],
    summary="Descargar un archivo ZIP de dataset (propietario o administrador)",
    responses={200: OpenApiTypes.BINARY, 401: None, 404: None},
)
@api_view(["GET"])
@authentication_classes([JWTAuthentication])
@permission_classes([IsAuthenticated])
@content_negotiation_class(PrivateFileContentNegotiation)
def dataset_private_media(request, id_dataset: int):
    """El ZIP sólo es visible para quien lo subió o un administrador."""
    dataset = Dataset.objects.filter(pk=id_dataset).first()
    if dataset is None or (
        not _es_admin(request.user) and dataset.fk_usuario_id != request.user.pk
    ):
        raise Http404
    nombre = _archivo_seguro(dataset.archivo, "datasets/archivos/", {".zip"})
    return _entregar_archivo(
        request, dataset.archivo, nombre, f"dataset-{id_dataset}.zip", adjunto=True
    )


@extend_schema(
    tags=["Administración"],
    summary="Descargar checkpoint de entrenamiento (propietario o administrador)",
    responses={200: OpenApiTypes.BINARY, 401: None, 404: None},
)
@api_view(["GET"])
@authentication_classes([JWTAuthentication])
@permission_classes([IsAuthenticated])
@content_negotiation_class(PrivateFileContentNegotiation)
def entrenamiento_private_media(request, id_entrenamiento: int):
    """El checkpoint queda limitado a su propietario y administradores."""
    entrenamiento = Entrenamiento.objects.filter(pk=id_entrenamiento).first()
    if entrenamiento is None or (
        not _es_admin(request.user) and entrenamiento.fk_usuario_id != request.user.pk
    ):
        raise Http404
    nombre = _archivo_seguro(
        entrenamiento.ruta_modelo, "modelos/entrenados/", {".pt"}
    )
    return _entregar_archivo(
        request, entrenamiento.ruta_modelo, nombre,
        f"modelo-{id_entrenamiento}.pt", adjunto=True,
    )
