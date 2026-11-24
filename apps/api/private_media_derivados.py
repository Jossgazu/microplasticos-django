"""Entrega variantes privadas con el contrato JWT de los originales."""

from django.http import Http404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    content_negotiation_class,
    permission_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import Analisis
from .private_media import (
    TIPOS_ARCHIVO,
    PrivateFileContentNegotiation,
    _entregar_archivo,
    _es_admin,
)
from .services.media_derivados import TAMANOS, fuente, obtener_derivado, programar_derivados


@extend_schema(
    tags=["Análisis"],
    operation_id="v1_private_media_analisis_derivado_retrieve",
    summary="Descargar una variante WebP privada del análisis",
    responses={200: OpenApiTypes.BINARY, 202: None, 401: None, 404: None},
)
@api_view(["GET"])
@authentication_classes([JWTAuthentication])
@permission_classes([IsAuthenticated])
@content_negotiation_class(PrivateFileContentNegotiation)
def analisis_private_media_derivado(request, id_analisis, tipo, variante):
    if tipo not in TIPOS_ARCHIVO or variante not in TAMANOS:
        raise Http404
    usuario = request.user
    qs = Analisis.objects.all()
    if not _es_admin(usuario):
        qs = qs.filter(fk_usuario_id=usuario.pk, fk_muestra__fk_usuario_id=usuario.pk)
    analisis = qs.filter(pk=id_analisis).first()
    if analisis is None:
        raise Http404
    _, huella = fuente(analisis, tipo)
    resultado = obtener_derivado(id_analisis, tipo, huella, variante)
    if resultado is None:
        programar_derivados(id_analisis, tipo, huella)
        return Response(
            {"detail": "Variante aún no disponible."}, status=202,
            headers={"Retry-After": "3", "Cache-Control": "private, no-store, max-age=0"},
        )
    ruta, nombre, ancho, alto = resultado
    # X-Accel-Redirect reinicia la entrega en Nginx y no conserva de forma
    # fiable el MIME ni los headers personalizados de dimensiones. Los WebP
    # reducidos se transmiten directamente, sin decodificar ni cargar en RAM.
    # Los originales, ZIP y checkpoints conservan su entrega acelerada.
    respuesta = _entregar_archivo(
        request, ruta, nombre, f"analisis-{id_analisis}-{tipo}-{variante}.webp",
        acelerar=False, tipo_mime="image/webp",
    )
    respuesta["X-Image-Width"] = str(ancho)
    respuesta["X-Image-Height"] = str(alto)
    return respuesta
