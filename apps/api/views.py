import csv
import json
import logging
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F, Max, Q, Sum
from django.db.models.deletion import ProtectedError
from django.http import HttpResponse, StreamingHttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.decorators import method_decorator
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_protect
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.negotiation import BaseContentNegotiation
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_api.views import StandardAPIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from .models import (
    Analisis,
    Casilla,
    Dataset,
    Entrenamiento,
    MediaImagen,
    Muestra,
    Particula,
    Usuario,
    nombre_original_seguro,
)
from .permissions import EsAdministrador
from .serializers import (
    AnalisisCreateSerializer,
    AnalisisReporteSerializer,
    AnalisisSerializer,
    DatasetAnalisisDetalleSerializer,
    DatasetAnalisisReporteSerializer,
    DatasetAnalisisResumenSerializer,
    DatasetSerializer,
    EntrenamientoCreateSerializer,
    EntrenamientoSerializer,
    ModeloCatalogoSerializer,
    ModeloImportarSerializer,
    ModeloMetadatosActualizarSerializer,
    MuestraAdminActualizarSerializer,
    MuestraSerializer,
    ParticulaColorRevisionSerializer,
    ParticulaSerializer,
    RegistroSerializer,
    TokenObtainPairSerializer,
    UsuarioAdminCreateSerializer,
    UsuarioAdminUpdateSerializer,
    UsuarioSerializer,
)
from .services.analisis import ejecutar_analisis
from .services.casillas import asociaciones_casillas_vigentes
from .services.datasets_analisis import (
    ESTADOS_DATASET,
    DatasetAnalisisEnProcesoError,
    datasets_analisis_en_cache,
    eliminar_lote_analisis,
    imagenes_lote,
    invalidar_datasets_analisis,
    lotes_con_totales,
    resumen_lote,
    totales_particulas_lotes,
)
from .services.entrenamiento import activar_entrenamiento, iniciar_entrenamiento
from .services.historial import historial_en_cache, invalidar_historial
from .services.identificacion_cuadricula import codigo_cuadricula_archivo
from .services.inferencia import ModeloNoDisponibleError
from .services.mediciones_geometricas import diametro_equivalente_2d, dimensiones_caja_um
from .services.modelos import (
    activar_modelo,
    catalogo_modelos,
    editar_modelo,
    modelo_en_uso,
    modelo_por_id,
    registrar_modelo_importado,
)
from .services.reportes_pdf import generar_pdf, html_informe
from .tasks import procesar_imagen

logger = logging.getLogger(__name__)


def formato_errores(serializer):
    return json.dumps(serializer.errors, ensure_ascii=False, default=str)


def redondear(valor, decimales=2):
    return round(float(valor), decimales) if valor is not None else None


def puede_consultar_analisis_ajeno(usuario):
    """Permite lectura global de resultados a administradores, no a investigadores."""
    return bool(
        usuario.is_superuser
        or getattr(getattr(usuario, "fk_rol", None), "nombre", "") == "ADMINISTRADOR"
    )


class _AuthSesionResponseSerializer(serializers.Serializer):
    """El refresh nunca viaja en el JSON; solo en una cookie HttpOnly."""

    access = serializers.CharField(read_only=True)
    user = UsuarioSerializer(read_only=True)


class _AuthAccessResponseSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)


class _AuthCsrfResponseSerializer(serializers.Serializer):
    csrfToken = serializers.CharField(read_only=True)


class AuthScopedRateThrottle(ScopedRateThrottle):
    """Leer cuotas vigentes para permitir overrides aislados por escenario de QA."""

    def get_rate(self):
        return api_settings.DEFAULT_THROTTLE_RATES.get(self.scope)


def _guardar_refresh_cookie(respuesta, token):
    respuesta.set_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        value=token,
        max_age=settings.AUTH_REFRESH_COOKIE_MAX_AGE,
        path=settings.AUTH_REFRESH_COOKIE_PATH,
        secure=settings.AUTH_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )
    return respuesta


def _borrar_refresh_cookie(respuesta):
    respuesta.delete_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        path=settings.AUTH_REFRESH_COOKIE_PATH,
        samesite=settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )
    return respuesta


class TokenCsrfView(StandardAPIView):
    """Entregar token CSRF legible por la SPA aunque esté en otro origen."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthScopedRateThrottle]
    throttle_scope = "auth_csrf"

    @extend_schema(
        tags=["Autenticación"],
        summary="Obtener un token CSRF para operaciones que consumen cookies",
        responses={200: _AuthCsrfResponseSerializer},
    )
    def get(self, request):
        # CsrfViewMiddleware adjunta la cookie cuando se llama get_token().
        return self.response({"csrfToken": get_token(request._request)})


@method_decorator(csrf_protect, name="dispatch")
class RegistroView(StandardAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthScopedRateThrottle]
    throttle_scope = "auth_register"

    @extend_schema(
        tags=["Autenticación"],
        summary="Registrar una cuenta de investigador",
        request=RegistroSerializer,
        responses={201: _AuthSesionResponseSerializer, 400: None, 403: None, 429: None},
    )
    def post(self, request):
        serializer = RegistroSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        usuario = serializer.save()
        refresh = TokenObtainPairSerializer.get_token(usuario)
        return _guardar_refresh_cookie(
            self.response(
                {"access": str(refresh.access_token), "user": UsuarioSerializer(usuario).data},
                status=status.HTTP_201_CREATED,
            ),
            str(refresh),
        )


@method_decorator(csrf_protect, name="dispatch")
class TokenObtainView(StandardAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthScopedRateThrottle]
    throttle_scope = "auth_login"

    @extend_schema(
        tags=["Autenticación"],
        summary="Iniciar sesión con correo o nombre de usuario",
        request=TokenObtainPairSerializer,
        responses={200: _AuthSesionResponseSerializer, 401: None, 403: None, 429: None},
    )
    def post(self, request):
        serializer = TokenObtainPairSerializer(
            data=request.data, context={"request": request}
        )
        try:
            valido = serializer.is_valid()
        except AuthenticationFailed:
            # DRF convierte AuthenticationFailed en 403 si no hay autenticador
            # que anuncie WWW-Authenticate; el login responde 401 de forma explícita.
            return self.error("Credenciales inválidas.", status=status.HTTP_401_UNAUTHORIZED)
        if not valido:
            return self.error(formato_errores(serializer), status=status.HTTP_401_UNAUTHORIZED)
        datos = serializer.validated_data
        return _guardar_refresh_cookie(
            self.response({"access": datos["access"], "user": datos["user"]}),
            datos["refresh"],
        )


@method_decorator(csrf_protect, name="dispatch")
class TokenRefreshView(StandardAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthScopedRateThrottle]
    throttle_scope = "auth_refresh"

    @extend_schema(
        tags=["Autenticación"],
        summary="Renovar access desde cookie HttpOnly, rotando y revocando el refresh anterior",
        request=None,
        responses={200: _AuthAccessResponseSerializer, 401: None, 403: None, 429: None},
    )
    def post(self, request):
        refresh_actual = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE_NAME)
        if not refresh_actual:
            return self.error("No hay una sesión de renovación activa.", status=status.HTTP_401_UNAUTHORIZED)
        serializer = TokenRefreshSerializer(data={"refresh": refresh_actual})
        try:
            valido = serializer.is_valid()
        except TokenError as exc:
            return _borrar_refresh_cookie(
                self.error(str(exc), status=status.HTTP_401_UNAUTHORIZED)
            )
        if not valido:
            return _borrar_refresh_cookie(
                self.error(formato_errores(serializer), status=status.HTTP_401_UNAUTHORIZED)
            )
        datos = serializer.validated_data
        resultado = self.response({"access": datos["access"]})
        # SimpleJWT invalidó la cookie anterior al rotar (BLACKLIST_AFTER_ROTATION).
        return _guardar_refresh_cookie(resultado, datos.get("refresh", refresh_actual))


class PerfilView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Autenticación"], responses=UsuarioSerializer)
    def get(self, request):
        return self.response(UsuarioSerializer(request.user).data)


@method_decorator(csrf_protect, name="dispatch")
class CerrarSesionView(StandardAPIView):
    # Logout también debe funcionar si expiró el access en memoria.
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthScopedRateThrottle]
    throttle_scope = "auth_logout"

    @extend_schema(
        tags=["Autenticación"],
        summary="Invalidar el token de refresco",
        request=None,
        responses={200: None, 403: None, 429: None},
    )
    def post(self, request):
        token = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE_NAME)
        if token:
            try:
                RefreshToken(token).blacklist()
            except TokenError:
                # Cookie vencida o ya invalidada: cerrar sesión sigue siendo idempotente.
                pass
        return _borrar_refresh_cookie(
            self.response({"detail": "Sesión cerrada correctamente."})
        )


class MuestraListCreateView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Muestras"],
        summary="Listar las muestras del usuario",
        operation_id="muestras_list",
        parameters=[
            OpenApiParameter("codigo", str, description="Búsqueda parcial por código."),
            OpenApiParameter("punto_monitoreo", str),
            OpenApiParameter("fecha_desde", str, description="Fecha YYYY-MM-DD."),
            OpenApiParameter("fecha_hasta", str, description="Fecha YYYY-MM-DD."),
        ],
        responses=MuestraSerializer(many=True),
    )
    def get(self, request):
        muestras = Muestra.objects.filter(fk_usuario=request.user).order_by(
            "-fecha_registro"
        )

        codigo = request.query_params.get("codigo")
        if codigo:
            muestras = muestras.filter(codigo__icontains=codigo)

        punto = request.query_params.get("punto_monitoreo")
        if punto:
            muestras = muestras.filter(punto_monitoreo__icontains=punto)

        fecha_desde = request.query_params.get("fecha_desde")
        if fecha_desde:
            try:
                fecha = parse_date(fecha_desde)
            except ValueError:
                fecha = None
            if fecha is None:
                return self.error(
                    "fecha_desde inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            muestras = muestras.filter(fecha_colecta__gte=fecha)

        fecha_hasta = request.query_params.get("fecha_hasta")
        if fecha_hasta:
            try:
                fecha = parse_date(fecha_hasta)
            except ValueError:
                fecha = None
            if fecha is None:
                return self.error(
                    "fecha_hasta inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            muestras = muestras.filter(fecha_colecta__lte=fecha)

        serializer = MuestraSerializer(muestras, many=True)
        return self.paginate(request, serializer.data)

    @extend_schema(
        tags=["Muestras"],
        summary="Registrar una muestra",
        request=MuestraSerializer,
        responses={201: MuestraSerializer, 400: None},
    )
    def post(self, request):
        serializer = MuestraSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        muestra = serializer.save(fk_usuario=request.user)
        invalidar_datasets_analisis(request.user.pk)
        return self.response(
            MuestraSerializer(muestra).data, status=status.HTTP_201_CREATED
        )


class MuestraDetailView(StandardAPIView):
    """Consulta/edición de la Muestra propia sin alterar los análisis del lote."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Muestras"],
        operation_id="muestras_detail",
        summary="Consultar una muestra propia para continuar una sesión",
        responses={200: MuestraSerializer, 404: None},
    )
    def get(self, request, pk):
        muestra = get_object_or_404(Muestra, pk=pk, fk_usuario=request.user)
        return self.response(MuestraSerializer(muestra).data)

    @extend_schema(
        tags=["Muestras"],
        operation_id="muestras_actualizar",
        summary="Editar metadatos de una muestra propia sin duplicar ni borrar sus imágenes",
        request=MuestraAdminActualizarSerializer,
        responses={200: MuestraSerializer, 400: None, 404: None},
    )
    def patch(self, request, pk):
        with transaction.atomic():
            muestra = get_object_or_404(
                Muestra.objects.select_for_update(), pk=pk, fk_usuario=request.user
            )
            serializer = MuestraAdminActualizarSerializer(
                muestra, data=request.data, partial=True
            )
            if not serializer.is_valid():
                return self.error(
                    formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST
                )
            serializer.save()
            transaction.on_commit(
                lambda: invalidar_datasets_analisis(request.user.pk)
            )
        return self.response(MuestraSerializer(muestra).data)


class AnalisisListCreateView(StandardAPIView):
    permission_classes = [IsAuthenticated]
    MAX_IMAGENES_POR_LOTE = 100

    @extend_schema(
        tags=["Análisis"],
        summary="Consultar el historial de análisis",
        operation_id="analisis_list",
        parameters=[
            OpenApiParameter("estado", str),
            OpenApiParameter("muestra", int, description="ID de la muestra."),
            OpenApiParameter("dataset", int, description="ID del lote DATASETM."),
            OpenApiParameter("fecha_desde", str, description="Fecha YYYY-MM-DD."),
            OpenApiParameter("fecha_hasta", str, description="Fecha YYYY-MM-DD."),
        ],
        responses=AnalisisSerializer(many=True),
    )
    def get(self, request):
        analisis = (
            Analisis.objects.filter(fk_usuario=request.user)
            .select_related("fk_muestra")
            .prefetch_related("particulas", "casillas__particulas", "archivos_media")
            .order_by("-fecha_analisis")
        )

        estado = request.query_params.get("estado")
        if estado:
            analisis = analisis.filter(estado=estado)

        muestra = request.query_params.get("muestra")
        if muestra:
            analisis = analisis.filter(fk_muestra_id=muestra)
        dataset = request.query_params.get("dataset")
        if dataset:
            analisis = analisis.filter(fk_dataset_id=dataset)

        fecha_desde = request.query_params.get("fecha_desde")
        if fecha_desde:
            try:
                fecha = parse_date(fecha_desde)
            except ValueError:
                fecha = None
            if fecha is None:
                return self.error(
                    "fecha_desde inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            analisis = analisis.filter(fecha_analisis__date__gte=fecha)

        fecha_hasta = request.query_params.get("fecha_hasta")
        if fecha_hasta:
            try:
                fecha = parse_date(fecha_hasta)
            except ValueError:
                fecha = None
            if fecha is None:
                return self.error(
                    "fecha_hasta inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            analisis = analisis.filter(fecha_analisis__date__lte=fecha)

        datos = historial_en_cache(
            request.user.pk, request,
            lambda: AnalisisSerializer(analisis, many=True, context={"request": request}).data,
        )
        return self.paginate(request, datos)

    @extend_schema(
        tags=["Análisis"],
        summary="Subir una imagen y encolar YOLO11 para procesamiento persistente",
        request=AnalisisCreateSerializer,
        responses={
            201: AnalisisSerializer,
            202: AnalisisSerializer,
            400: None,
            401: None,
            503: None,
        },
    )
    def post(self, request):
        serializer = AnalisisCreateSerializer(
            data=request.data, context={"request": request}
        )
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)

        lote = serializer.validated_data.get("fk_dataset")
        if lote is None:
            # Compatibilidad con clientes que aún envían una imagen suelta sin
            # dataset_id. Cada envío independiente constituye su propio lote.
            muestra = serializer.validated_data["fk_muestra"]
            lote = Dataset.objects.create(
                fk_muestra=muestra,
                fk_usuario=request.user,
                nombre=f"Imagen individual · {muestra.codigo}"[:80],
                version="lote-" + uuid4().hex[:15],
                descripcion="Lote individual creado por cliente antiguo",
            )
        try:
            with transaction.atomic():
                # Evitar que dos subidas simultáneas superen el límite en PostgreSQL.
                # ANALISIS es la fuente de verdad si el contador histórico difiere.
                Dataset.objects.select_for_update().get(pk=lote.pk)
                if Analisis.objects.filter(fk_dataset_id=lote.pk).count() >= self.MAX_IMAGENES_POR_LOTE:
                    return self.error(
                        f"Un lote admite como máximo {self.MAX_IMAGENES_POR_LOTE} imágenes.",
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # El archivo guardado utiliza UUID; conservar su nombre original
                # permite reconstruir "Linea" y "Cuadrado" en los informes.
                nombre_recibido = nombre_original_seguro(
                    serializer.validated_data["ruta_imagen_original"].name
                )
                analisis = serializer.save(
                    fk_usuario=request.user,
                    fk_dataset=lote,
                    nombre_archivo_original=nombre_recibido,
                    modelo_version=modelo_en_uso()[0]["version"],
                    estado="EN_COLA" if settings.ANALISIS_ASINCRONO else "EN_PROCESO",
                )
                # MEDIA apunta al mismo FileField UUID, sin duplicar archivos.
                MediaImagen.registrar(analisis, "ORIGINAL")
                Dataset.objects.filter(pk=lote.pk).update(total_imagenes=F("total_imagenes") + 1)
        except OSError:
            logger.exception(
                "No se pudo almacenar la imagen original del usuario %s",
                request.user.pk,
            )
            return self.error(
                "El servidor no pudo guardar la imagen. Comprueba el almacenamiento.",
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        invalidar_historial(request.user.pk)
        invalidar_datasets_analisis(request.user.pk)
        if settings.ANALISIS_ASINCRONO:
            identificador_tarea = str(uuid4())
            analisis.id_tarea = identificador_tarea
            analisis.save(update_fields=["id_tarea"])
            try:
                # Encolar DESPUÉS de crear el registro, para que el worker
                # encuentre la imagen en el volumen compartido.
                procesar_imagen.apply_async(
                    args=[analisis.pk], task_id=identificador_tarea, queue="analisis"
                )
            except Exception:
                logger.exception("No se pudo encolar el análisis %s", analisis.pk)
                analisis.estado = "ERROR"
                analisis.error_procesamiento = "El servicio de cola no está disponible."
                analisis.save(update_fields=["estado", "error_procesamiento"])
                invalidar_datasets_analisis(request.user.pk)
                return self.error(
                    "El servicio de procesamiento está temporalmente no disponible.",
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            return self.response(
                AnalisisSerializer(analisis, context={"request": request}).data,
                status=status.HTTP_202_ACCEPTED,
            )

        try:
            analisis = ejecutar_analisis(analisis)
        except ModeloNoDisponibleError as exc:
            analisis.estado = "ERROR"
            analisis.error_procesamiento = "No se pudo ejecutar el modelo YOLO."
            analisis.save(update_fields=["estado", "error_procesamiento"])
            invalidar_datasets_analisis(request.user.pk)
            return self.error(str(exc), status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception:
            logger.exception("Error persistiendo resultado del análisis %s", analisis.pk)
            analisis.estado = "ERROR"
            analisis.error_procesamiento = "El análisis no pudo completarse."
            analisis.save(update_fields=["estado", "error_procesamiento"])
            invalidar_datasets_analisis(request.user.pk)
            return self.error(
                "El servidor no pudo completar el análisis. Consulta los registros.",
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        invalidar_datasets_analisis(request.user.pk)
        return self.response(
            AnalisisSerializer(analisis, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class PaginacionDatasetsAnalisis(PageNumberPagination):
    """Pagina en SQL sin convertir todo el historial a una lista Python."""

    page_size = 6
    max_page_size = 100
    page_size_query_param = "page_size"
    page_query_param = "page"

    def paginate_queryset(self, queryset, request, view=None):
        # `p` es el parámetro de la API histórica; `page` es el del nuevo cliente.
        if "page" not in request.query_params and "p" in request.query_params:
            self.page_query_param = "p"
        return super().paginate_queryset(queryset, request, view)

    def get_page_size(self, request):
        try:
            solicitado = int(request.query_params.get("page_size", self.page_size))
        except (ValueError, TypeError):
            return self.page_size
        return max(1, min(solicitado, self.max_page_size))


class DatasetsAnalisisListView(StandardAPIView):
    permission_classes = [IsAuthenticated]
    global_admin = False

    @extend_schema(
        tags=["Datasets de análisis"],
        operation_id="datasets_analisis_list",
        summary="Listar datasets (lotes independientes) del usuario",
        parameters=[
            OpenApiParameter("page", int, description="Página; también se acepta p."),
            OpenApiParameter("page_size", int, description="Entre 1 y 100, por defecto 6."),
            OpenApiParameter("codigo", str),
            OpenApiParameter("punto_monitoreo", str),
            OpenApiParameter("buscar", str, description="Código de muestra, nombre del lote, lugar o ID de dataset."),
            OpenApiParameter("estado", str, description="Estado agregado del lote."),
            OpenApiParameter("fecha_desde", str, description="Fecha de colecta YYYY-MM-DD."),
            OpenApiParameter("fecha_hasta", str, description="Fecha de colecta YYYY-MM-DD."),
        ],
        responses=DatasetAnalisisResumenSerializer(many=True),
    )
    def get(self, request):
        estado = request.query_params.get("estado")
        if estado and estado not in ESTADOS_DATASET:
            return self.error("Estado de dataset inválido.", status=status.HTTP_400_BAD_REQUEST)

        fechas = {}
        for nombre, operador in (("fecha_desde", "gte"), ("fecha_hasta", "lte")):
            valor = request.query_params.get(nombre)
            if valor:
                try:
                    fecha = parse_date(valor)
                except ValueError:
                    fecha = None
                if fecha is None:
                    return self.error(
                        f"{nombre} inválida. Use el formato YYYY-MM-DD.",
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                fechas[f"fecha_colecta__{operador}"] = fecha

        usuario = request.query_params.get("usuario")
        if usuario and self.global_admin and not usuario.isdecimal():
            return self.error("usuario debe ser un ID numérico.", status=status.HTTP_400_BAD_REQUEST)

        buscar = request.query_params.get("buscar", "").strip()
        if len(buscar) > 200:
            return self.error("La búsqueda admite hasta 200 caracteres.", status=status.HTTP_400_BAD_REQUEST)

        def calcular():
            lotes = lotes_con_totales(global_admin=self.global_admin, usuario=request.user)
            if buscar:
                coincidencia = (
                    Q(fk_muestra__codigo__icontains=buscar)
                    | Q(nombre__icontains=buscar)
                    | Q(fk_muestra__punto_monitoreo__icontains=buscar)
                )
                id_texto = buscar.removeprefix("#")
                if id_texto.isascii() and id_texto.isdecimal() and len(id_texto) <= 10:
                    id_buscado = int(id_texto)
                    if 0 < id_buscado <= 2147483647:
                        coincidencia |= Q(pk=id_buscado)
                lotes = lotes.filter(coincidencia)
            if request.query_params.get("codigo"):
                lotes = lotes.filter(
                    fk_muestra__codigo__icontains=request.query_params["codigo"]
                )
            if request.query_params.get("punto_monitoreo"):
                lotes = lotes.filter(
                    fk_muestra__punto_monitoreo__icontains=request.query_params["punto_monitoreo"]
                )
            if fechas:
                lotes = lotes.filter(**{
                    f"fk_muestra__{clave}": valor for clave, valor in fechas.items()
                })
            if estado:
                lotes = lotes.filter(estado_dataset=estado)
            if usuario and self.global_admin:
                lotes = lotes.filter(fk_usuario_id=int(usuario))

            paginator = PaginacionDatasetsAnalisis()
            pagina = paginator.paginate_queryset(lotes, request, view=self)
            totales = totales_particulas_lotes(pagina)
            return {
                "count": paginator.page.paginator.count,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": [
                    resumen_lote(lote, request, totales.get(lote.pk, 0))
                    for lote in pagina
                ],
            }

        datos = datasets_analisis_en_cache(
            request, global_admin=self.global_admin, calcular=calcular
        )
        return Response({"success": True, "status": 200, **datos})

    @extend_schema(
        tags=["Datasets de análisis"],
        summary="Crear un lote de imágenes independiente para una muestra existente",
        operation_id="datasets_analisis_crear_lote",
        request={"application/json": {
            "type": "object", "required": ["id_muestra"],
            "properties": {
                "id_muestra": {"type": "integer"},
                "nombre": {"type": "string", "maxLength": 80},
                "clave_lote": {"type": "string", "format": "uuid"},
            },
        }},
        responses={201: DatasetAnalisisResumenSerializer, 200: DatasetAnalisisResumenSerializer},
    )
    def post(self, request):
        """Un lote nuevo por flujo; `clave_lote` permite repetir POST sin duplicar."""
        if not isinstance(request.data, dict):
            return self.error("Se esperaba un objeto JSON.", status=status.HTTP_400_BAD_REQUEST)
        desconocidos = set(request.data) - {"id_muestra", "nombre", "clave_lote"}
        if desconocidos:
            return self.error("La solicitud contiene campos no permitidos.", status=status.HTTP_400_BAD_REQUEST)
        id_muestra = request.data.get("id_muestra")
        if (isinstance(id_muestra, bool) or not isinstance(id_muestra, int)
                or id_muestra <= 0):
            return self.error("id_muestra debe ser un entero positivo.", status=status.HTTP_400_BAD_REQUEST)
        nombre = request.data.get("nombre", "")
        if not isinstance(nombre, str) or len(nombre.strip()) > 80:
            return self.error("nombre debe tener como máximo 80 caracteres.", status=status.HTTP_400_BAD_REQUEST)
        clave = request.data.get("clave_lote")
        if clave is not None:
            try:
                if not isinstance(clave, str):
                    raise ValueError("Se esperaba un UUID.")
                clave = UUID(clave)
            except (ValueError, AttributeError):
                return self.error("clave_lote debe ser un UUID válido.", status=status.HTTP_400_BAD_REQUEST)
        version = "lote-" + (clave.hex if clave else uuid4().hex)[:15]

        with transaction.atomic():
            muestra = get_object_or_404(
                Muestra.objects.select_for_update(), pk=id_muestra, fk_usuario=request.user
            )
            existente = Dataset.objects.filter(
                fk_muestra=muestra, fk_usuario=request.user, version=version,
            ).first()
            if existente:
                nuevo = False
                lote = existente
            else:
                lote = Dataset.objects.create(
                    fk_muestra=muestra,
                    fk_usuario=request.user,
                    nombre=nombre.strip() or f"Lote · {muestra.codigo}"[:80],
                    version=version,
                    descripcion="Lote de análisis de imágenes de microplásticos",
                )
                nuevo = True

        invalidar_datasets_analisis(request.user.pk)
        lote = get_object_or_404(lotes_con_totales(usuario=request.user), pk=lote.pk)
        return self.response(
            resumen_lote(lote, request),
            status=status.HTTP_201_CREATED if nuevo else status.HTTP_200_OK,
        )


class DatasetsAnalisisDetailView(StandardAPIView):
    permission_classes = [IsAuthenticated]
    global_admin = False

    @extend_schema(
        tags=["Datasets de análisis"],
        operation_id="datasets_analisis_detail",
        summary="Ver imágenes y totales de un dataset sin cargar cada partícula",
        responses={200: DatasetAnalisisDetalleSerializer, 404: None},
    )
    def get(self, request, pk):
        def calcular():
            lote = get_object_or_404(
                lotes_con_totales(global_admin=self.global_admin, usuario=request.user),
                pk=pk,
            )
            totales = totales_particulas_lotes([lote])
            datos = resumen_lote(lote, request, totales.get(pk, 0))
            datos["analisis"] = imagenes_lote(lote, request)
            return datos

        datos = datasets_analisis_en_cache(
            request, global_admin=self.global_admin, calcular=calcular
        )
        return self.response(datos)


class DatasetsAnalisisReporteView(StandardAPIView):
    """Agrupa los detalles completos para revisar un lote en una petición."""
    permission_classes = [IsAuthenticated]
    global_admin = False

    @extend_schema(
        tags=["Datasets de análisis"],
        operation_id="datasets_analisis_reporte",
        summary="Consultar el reporte agrupado de un lote",
        responses={200: DatasetAnalisisReporteSerializer, 404: None},
    )
    def get(self, request, pk):
        lote = get_object_or_404(
            lotes_con_totales(global_admin=self.global_admin, usuario=request.user),
            pk=pk,
        )
        totales = totales_particulas_lotes([lote])
        dataset = resumen_lote(lote, request, totales.get(pk, 0))
        dataset["analisis"] = imagenes_lote(lote, request)
        # Congelar la pertenencia de esta lectura: un análisis que termine
        # entre consultas aparecerá en el siguiente reporte, no a medias.
        ids_completados = [
            item["id_analisis"] for item in dataset["analisis"]
            if item["estado"] == "COMPLETADO"
        ]
        completados = (
            Analisis.objects.filter(
                fk_dataset=lote, fk_muestra_id=lote.fk_muestra_id,
                fk_usuario_id=lote.fk_usuario_id, estado="COMPLETADO",
                pk__in=ids_completados,
            )
            .select_related("fk_muestra")
            .prefetch_related("particulas", "casillas__particulas", "archivos_media")
            .order_by("-fecha_analisis", "-pk")
        )
        details = AnalisisSerializer(completados, many=True, context={"request": request})
        # Sin caché del reporte: una corrección de color debe leerse de inmediato.
        return self.response({"dataset": dataset, "details": details.data})


class AdminDatasetsAnalisisReporteView(DatasetsAnalisisReporteView):
    permission_classes = [IsAuthenticated, EsAdministrador]
    global_admin = True

    @extend_schema(
        tags=["Administración", "Datasets de análisis"],
        operation_id="admin_datasets_analisis_reporte",
        summary="Consultar el reporte agrupado de un lote de cualquier usuario",
        responses={200: DatasetAnalisisReporteSerializer, 403: None, 404: None},
    )
    def get(self, request, pk):
        return super().get(request, pk)


class AdminDatasetsAnalisisListView(DatasetsAnalisisListView):
    permission_classes = [IsAuthenticated, EsAdministrador]
    global_admin = True
    # La creación de lotes se realiza exclusivamente por la API de usuario.
    # Evita duplicar el operationId OpenAPI heredado de POST.
    http_method_names = ["get", "head", "options"]

    @extend_schema(
        tags=["Administración", "Datasets de análisis"],
        operation_id="admin_datasets_analisis_list",
        summary="Todos los lotes de imágenes de los usuarios",
        parameters=[
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
            OpenApiParameter("codigo", str),
            OpenApiParameter("punto_monitoreo", str),
            OpenApiParameter("buscar", str),
            OpenApiParameter("estado", str),
            OpenApiParameter("usuario", int, description="Filtrar por ID del dueño."),
        ],
        responses=DatasetAnalisisResumenSerializer(many=True),
    )
    def get(self, request):
        return super().get(request)


class AdminDatasetsAnalisisDetailView(DatasetsAnalisisDetailView):
    permission_classes = [IsAuthenticated, EsAdministrador]
    global_admin = True

    @extend_schema(
        tags=["Administración", "Datasets de análisis"],
        operation_id="admin_datasets_analisis_detail",
        summary="Ver imágenes de cualquier usuario por ID de dataset",
        responses={200: DatasetAnalisisDetalleSerializer, 404: None},
    )
    def get(self, request, pk):
        return super().get(request, pk)

    @extend_schema(
        tags=["Administración", "Datasets de análisis"],
        operation_id="admin_datasets_analisis_actualizar",
        summary="Editar los metadatos de un lote de cualquier usuario",
        request=MuestraAdminActualizarSerializer,
        responses={200: DatasetAnalisisDetalleSerializer, 400: None, 404: None},
    )
    def patch(self, request, pk):
        with transaction.atomic():
            lote = get_object_or_404(
                Dataset.objects.select_for_update(), pk=pk, fk_muestra__isnull=False,
            )
            muestra = get_object_or_404(
                Muestra.objects.select_for_update(), pk=lote.fk_muestra_id
            )
            serializer = MuestraAdminActualizarSerializer(
                muestra, data=request.data, partial=True
            )
            if not serializer.is_valid():
                return self.error(
                    formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST
                )
            serializer.save()
            id_usuario = muestra.fk_usuario_id
            transaction.on_commit(lambda: invalidar_datasets_analisis(id_usuario))

        # Regresa el mismo formato que GET /<id>/, actualizado desde PostgreSQL.
        actualizado = get_object_or_404(
            lotes_con_totales(global_admin=True), pk=pk
        )
        totales = totales_particulas_lotes([actualizado])
        resultado = resumen_lote(actualizado, request, totales.get(pk, 0))
        resultado["analisis"] = imagenes_lote(actualizado, request)
        return self.response(resultado)

    @extend_schema(
        tags=["Administración", "Datasets de análisis"],
        operation_id="admin_datasets_analisis_eliminar",
        summary="Eliminar un lote terminado, sus análisis, partículas y archivos propios",
        description=(
            "Rechaza con HTTP 409 los lotes con análisis EN_COLA o EN_PROCESO. "
            "Elimina Particula, Analisis y Dataset en una transacción. "
            "Conserva Muestra y sus otros lotes. Tras el commit "
            "invalida los cachés y elimina imágenes originales/anotadas que no "
            "estén referenciadas en otras tablas; si falla el storage, registra "
            "el error para limpieza posterior."
        ),
        request=None,
        responses={200: None, 404: None, 409: None},
    )
    def delete(self, request, pk):
        try:
            resultado = eliminar_lote_analisis(pk)
        except DatasetAnalisisEnProcesoError as exc:
            return self.error(str(exc), status=status.HTTP_409_CONFLICT)
        except (ProtectedError, IntegrityError):
            logger.exception("El dataset %s contiene referencias que impiden eliminarlo", pk)
            return self.error(
                "El dataset tiene referencias protegidas y no pudo eliminarse.",
                status=status.HTTP_409_CONFLICT,
            )
        return self.response(resultado)


class AnalisisDetailView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Análisis"],
        summary="Consultar el detalle y las partículas de un análisis",
        operation_id="analisis_detail",
        responses={200: AnalisisSerializer, 404: None},
    )
    def get(self, request, pk):
        # La lectura de informes está permitida al propietario y al
        # administrador. Las acciones de creación/edición siguen bajo sus
        # controles de propiedad; esto no concede acceso a investigadores ajenos.
        visibles = Analisis.objects.select_related("fk_muestra").prefetch_related(
            "particulas", "casillas__particulas", "archivos_media",
        )
        if not puede_consultar_analisis_ajeno(request.user):
            visibles = visibles.filter(fk_usuario=request.user)
        analisis = get_object_or_404(
            visibles,
            pk=pk,
        )
        serializer = AnalisisSerializer(analisis, context={"request": request})
        return self.response(serializer.data)


class ParticulaColorRevisionView(StandardAPIView):
    """Corrección explícita por inspección visual; no altera el resultado YOLO."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    @extend_schema(request=ParticulaColorRevisionSerializer, responses=ParticulaSerializer)
    def patch(self, request, pk):
        serializer = ParticulaColorRevisionSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error("Selecciona una categoría de color válida.", status=status.HTTP_400_BAD_REQUEST)
        color = serializer.validated_data["color"]
        with transaction.atomic():
            visibles = Particula.objects.select_related("fk_analisis").filter(fk_analisis__fk_usuario=request.user)
            particula = get_object_or_404(visibles.select_for_update(), pk=pk)
            if particula.fk_analisis.estado != "COMPLETADO":
                return self.error("El análisis todavía no está completado.", status=status.HTTP_409_CONFLICT)
            if particula.color_automatico is None:
                particula.color_automatico = particula.clase_n3
            particula.clase_n3 = color
            particula.fecha_revision_color = timezone.now()
            particula.save(update_fields=["clase_n3", "color_automatico", "fecha_revision_color"])
            propietario = particula.fk_analisis.fk_usuario_id
            transaction.on_commit(lambda: invalidar_historial(propietario))
            transaction.on_commit(lambda: invalidar_datasets_analisis(propietario))
        return self.response(ParticulaSerializer(particula).data)


class AnalisisReporteView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Análisis"],
        summary="Obtener el reporte consolidado",
        operation_id="analisis_reporte",
        responses={200: AnalisisReporteSerializer, 404: None},
    )
    def get(self, request, pk):
        visibles = Analisis.objects.select_related("fk_muestra")
        if not puede_consultar_analisis_ajeno(request.user):
            visibles = visibles.filter(fk_usuario=request.user)
        analisis = get_object_or_404(
            visibles,
            pk=pk,
        )
        particulas = Particula.objects.filter(fk_analisis=analisis)

        resumen = particulas.aggregate(
            total_particulas=Count("id_particula"),
            area_total_um2=Sum("area_um2"),
            area_promedio_um2=Avg("area_um2"),
            area_maxima_um2=Max("area_um2"),
            perimetro_promedio_um=Avg("perimetro_um"),
            circularidad_promedio=Avg("circularidad"),
            convexidad_promedio=Avg("convexidad"),
        )
        resumen = {
            "total_particulas": resumen["total_particulas"],
            "area_total_um2": redondear(resumen["area_total_um2"]),
            "area_promedio_um2": redondear(resumen["area_promedio_um2"]),
            "area_maxima_um2": redondear(resumen["area_maxima_um2"]),
            "perimetro_promedio_um": redondear(resumen["perimetro_promedio_um"]),
            "circularidad_promedio": redondear(resumen["circularidad_promedio"], 4),
            "convexidad_promedio": redondear(resumen["convexidad_promedio"], 4),
        }

        def distribucion(campo):
            filas = (
                particulas.exclude(**{f"{campo}__isnull": True})
                .exclude(**{campo: ""})
                .values(campo)
                .annotate(total=Count("id_particula"))
                .order_by("-total", campo)
            )
            return [
                {"clase": fila[campo], "total": fila["total"]} for fila in filas
            ]

        reporte = {
            "analisis": {
                "id_analisis": analisis.id_analisis,
                "muestra": analisis.fk_muestra.codigo,
                "punto_monitoreo": analisis.fk_muestra.punto_monitoreo,
                "fecha_colecta": analisis.fk_muestra.fecha_colecta,
                "fecha_analisis": analisis.fecha_analisis,
                "modelo_version": analisis.modelo_version,
                "canal_led": analisis.canal_led,
                "estado": analisis.estado,
                "tiempo_procesamiento_s": redondear(
                    analisis.tiempo_procesamiento_s
                ),
            },
            "resumen": resumen,
            "distribucion": {
                "n1": distribucion("clase_n1"),
                "n2": distribucion("clase_n2"),
                "n3": distribucion("clase_n3"),
                "n4": distribucion("clase_n4"),
            },
        }
        return self.response(reporte)


class DocumentoContentNegotiation(BaseContentNegotiation):
    """Evita 406 del preflight de DRF para una HttpResponse binaria/HTML.

    DRF usa JSON solo para errores estructurados; las respuestas de éxito
    conservan el Content-Type nativo del HttpResponse (application/pdf o HTML).
    """

    def select_parser(self, request, parsers):
        return parsers[0] if parsers else None

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class ResultadosExportarPdfView(StandardAPIView):
    """Descarga un PDF A4 desde una plantilla HTML de Django, sin Ctrl+P."""

    permission_classes = [IsAuthenticated]
    # Respuestas exitosas son HttpResponse PDF/HTML, no objetos DRF Response.
    # DRF negociaba Accept: application/pdf contra su renderer JSON y respondía
    # HTTP 406 antes de entrar en get(). Para errores se conserva JSON estándar
    # sin requerir que el cliente pida también application/json.
    content_negotiation_class = DocumentoContentNegotiation
    renderer_classes = [JSONRenderer]
    # La vista previa reutiliza exactamente el HTML del PDF y sus reglas de acceso.
    formato = "pdf"
    MAX_ANALISIS = 25

    @extend_schema(
        tags=["Resultados"],
        summary="Exportar informe de detecciones en PDF estandarizado",
        operation_id="resultados_exportar_pdf",
        parameters=[OpenApiParameter(
            "analisis_ids", str, required=True,
            description="IDs de 1 a 25 análisis de la misma muestra, separados por comas.",
        )],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY, 400: None, 404: None, 503: None},
    )
    def get(self, request):
        raw = request.query_params.get("analisis_ids", "")
        partes = [parte.strip() for parte in raw.split(",")]
        if not raw or not partes or any(
            not parte.isascii()
            or not parte.isdecimal()
            or len(parte) > 10
            or int(parte) <= 0
            for parte in partes
        ):
            return self.error(
                "analisis_ids debe contener IDs positivos separados por coma.",
                status=status.HTTP_400_BAD_REQUEST,
            )
        ids = list(dict.fromkeys(int(parte) for parte in partes))
        if len(ids) > self.MAX_ANALISIS:
            return self.error(
                f"Se pueden exportar como máximo {self.MAX_ANALISIS} análisis por documento.",
                status=status.HTTP_400_BAD_REQUEST,
            )

        visibles = Analisis.objects.select_related("fk_muestra").prefetch_related(
            "particulas", "casillas", "archivos_media",
        )
        if not puede_consultar_analisis_ajeno(request.user):
            visibles = visibles.filter(fk_usuario=request.user)
        encontrados = {item.pk: item for item in visibles.filter(pk__in=ids)}
        # No revelar por cuál de los IDs falló la autorización o la búsqueda.
        if len(encontrados) != len(ids):
            return self.error("Análisis no encontrado.", status=status.HTTP_404_NOT_FOUND)
        analisis = [encontrados[id_analisis] for id_analisis in ids]
        if len({item.fk_muestra_id for item in analisis}) > 1:
            return self.error(
                "Seleccione análisis de una misma muestra para el informe PDF.",
                status=status.HTTP_400_BAD_REQUEST,
            )
        # El enlace legacy no debe volver a mezclar lotes diferentes aunque
        # ambos procedan de la misma Muestra. Exportar siempre por DATASETM.
        if len({item.fk_dataset_id for item in analisis}) > 1:
            return self.error(
                "No se pueden combinar análisis de datasets diferentes en un PDF.",
                status=status.HTTP_400_BAD_REQUEST,
            )

        return self._respuesta_informe(analisis)

    def _respuesta_informe(self, analisis, *, id_lote=None, particula_ids=None,
                           nombre_archivo=None):
        opciones = {"particula_ids": particula_ids} if particula_ids is not None else {}
        if self.formato == "html":
            try:
                respuesta = HttpResponse(html_informe(analisis, **opciones), content_type="text/html; charset=utf-8")
            except Exception:
                logger.exception("Error al preparar vista previa de informe")
                return self.error("No se pudo preparar el informe.", status=status.HTTP_503_SERVICE_UNAVAILABLE)
            respuesta["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            )
        else:
            try:
                pdf = generar_pdf(analisis, **opciones)
            except Exception:
                logger.exception("Error al generar informe PDF")
                return self.error("No se pudo generar el PDF.", status=status.HTTP_503_SERVICE_UNAVAILABLE)
            respuesta = HttpResponse(pdf, content_type="application/pdf")
            codigo = slugify(analisis[0].fk_muestra.codigo)[:65] or "muestra"
            sufijo = f"-dataset-{id_lote}" if id_lote is not None else ""
            nombre_archivo = nombre_archivo or f"microplastscan-reporte-{codigo}{sufijo}.pdf"
            respuesta["Content-Disposition"] = (
                f'attachment; filename="{nombre_archivo}"'
            )

        respuesta["Cache-Control"] = "private, no-store"
        respuesta["X-Content-Type-Options"] = "nosniff"
        return respuesta


class DatasetReportePdfView(ResultadosExportarPdfView):
    """Exportación canónica por lote DATASETM (no por muestra ni IDs hijos)."""

    @extend_schema(
        tags=["Datasets de análisis"],
        summary="Descargar reporte PDF de todas las imágenes de un dataset de análisis",
        operation_id="datasets_analisis_reporte_pdf",
        parameters=[],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY, 404: None, 409: None, 503: None},
    )
    def get(self, request, pk):
        lotes = Dataset.objects.filter(fk_muestra__isnull=False)
        if not puede_consultar_analisis_ajeno(request.user):
            lotes = lotes.filter(fk_usuario=request.user)
        lote = get_object_or_404(lotes, pk=pk)
        analisis = Analisis.objects.filter(
            fk_dataset=lote,
            fk_muestra=lote.fk_muestra,
            fk_usuario=lote.fk_usuario,
        ).select_related("fk_muestra").prefetch_related(
            "particulas", "casillas", "archivos_media",
        )
        # Orden estable para generar el mismo informe al repetir la descarga.
        analisis = list(analisis.order_by("id_analisis"))
        if not analisis:
            return self.error(
                "Este dataset todavía no contiene análisis para exportar.",
                status=status.HTTP_409_CONFLICT,
            )
        return self._respuesta_informe(analisis, id_lote=lote.pk)


class DatasetVistaPreviaView(DatasetReportePdfView):
    """Previsualización HTML del mismo dataset con idéntica autorización."""

    formato = "html"

    @extend_schema(
        tags=["Datasets de análisis"],
        summary="Previsualizar en HTML el informe de un dataset de análisis",
        operation_id="datasets_analisis_reporte_vista_previa",
        parameters=[],
        responses={(200, "text/html"): OpenApiTypes.STR, 404: None, 409: None},
    )
    def get(self, request, pk):
        return super().get(request, pk)


class ResultadosVistaPreviaView(ResultadosExportarPdfView):
    """Vista HTML autenticada para revisar el diseño único antes de imprimir."""

    formato = "html"

    @extend_schema(
        tags=["Resultados"],
        summary="Previsualizar el informe estandarizado en HTML",
        operation_id="resultados_vista_previa_html",
        parameters=[OpenApiParameter("analisis_ids", str, required=True)],
        responses={(200, "text/html"): str, 400: None, 404: None},
    )
    def get(self, request):
        return super().get(request)


class Echo:
    def write(self, value):
        return value


class ResultadosExportarView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _nombre_csv(request, *, analisis_id=None, analisis_ids=None,
                    muestra_codigo=None, estado=None, fecha_desde=None, fecha_hasta=None):
        """Nombre reproducible y seguro para el lote exportado, incluso sin detecciones.

        Las fechas corresponden a la colecta y a la descarga en Perú, NO
        pretenden ser la fecha de cada micrografía individual del lote.
        """
        fecha_exportacion = timezone.now().astimezone(ZoneInfo("America/Lima")).date().isoformat()
        nombre_generico = f"microplastscan_resultados_exportado-{fecha_exportacion}.csv"
        if not analisis_id and not analisis_ids and not muestra_codigo:
            return nombre_generico
        analisis = Analisis.objects.all()
        if not puede_consultar_analisis_ajeno(request.user):
            analisis = analisis.filter(fk_usuario=request.user)
        if analisis_id:
            analisis = analisis.filter(pk=analisis_id)
        if analisis_ids:
            analisis = analisis.filter(pk__in=analisis_ids)
        if muestra_codigo:
            analisis = analisis.filter(fk_muestra__codigo__iexact=muestra_codigo)
        if estado:
            analisis = analisis.filter(estado=estado)
        if fecha_desde:
            analisis = analisis.filter(fecha_analisis__date__gte=fecha_desde)
        if fecha_hasta:
            analisis = analisis.filter(fecha_analisis__date__lte=fecha_hasta)
        resumenes = list(analisis.values_list(
            "fk_muestra__codigo", "fk_muestra__fecha_colecta", "fk_dataset_id",
        ).distinct()[:2])
        if len(resumenes) != 1:
            return nombre_generico
        codigo, colecta, lote_id = resumenes[0]
        codigo_seguro = slugify(codigo, allow_unicode=False)[:40] or "muestra"
        lote = f"lote-{lote_id}" if lote_id else "lote-sin-id"
        fecha_colecta = colecta.isoformat() if colecta else "sin-fecha"
        return f"microplastscan_{codigo_seguro}_{lote}_colecta-{fecha_colecta}_exportado-{fecha_exportacion}.csv"

    GRUPOS_LABORATORIO = (
        "Posición", "", "Conteo", "Morfologia", "", "", "", "", "", "",
    )
    COLUMNAS_LABORATORIO = (
        "Linea", "Cuadrado", "Cantidad", "Tipo", "Color",
        "Altura total µm", "Diametro µm", "Volumen cm3", "Diametro en mm", "altura en mm",
    )
    # El formato casillas conserva su cabecera previa de once columnas.
    COLUMNAS_CASILLAS = COLUMNAS_LABORATORIO[:-1] + (
        "Casilla detectada", "Partículas en casilla",
    )
    # El CSV científico conserva su propia cabecera y trazabilidad.
    # El cuadrante físico solo procede de un código explícito del nombre
    # original de la imagen; no se deriva del orden de las casillas YOLO.
    COLUMNAS_CIENTIFICO = (
        "id_dataset", "codigo_muestra", "id_analisis", "nombre_imagen",
        "id_particula", "estado_detector_casillas", "contada_en_casilla",
        "id_casilla_yolo", "casilla_yolo_ordinal",
        "linea_fisica_archivo", "cuadrante_fisico_archivo",
        "forma", "color_categoria", "color_rgb", "fuente_color",
        "area_um2", "longitud_caja_um", "ancho_caja_um",
        "diametro_equivalente_2d_um", "volumen_estimado_cm3",
        "metodo_volumen", "escala_um_por_pixel",
    )

    # Permanece disponible como ?formato=tecnico para consumidores previos.
    COLUMNAS = (
        "muestra",
        "punto_monitoreo",
        "fecha_colecta",
        "id_analisis",
        "fecha_analisis",
        "modelo_version",
        "canal_led",
        "estado_analisis",
        "id_particula",
        "area_um2",
        "perimetro_um",
        "circularidad",
        "convexidad",
        "clase_n1",
        "confianza_n1",
        "clase_n2",
        "confianza_n2",
        "clase_n3",
        "confianza_n3",
        "clase_n4",
        "confianza_n4",
        "bbox_xyxy",
        "segmentacion_xy",
        "color_rgb",
        "fuente_color",
        "escala_um_por_pixel",
        "id_casilla",
        "casilla",
        "particulas_en_casilla",
    )

    @extend_schema(
        tags=["Resultados"],
        summary="Exportar partículas en formato CSV",
        parameters=[
            OpenApiParameter("analisis", int),
            OpenApiParameter("analisis_ids", str, description="IDs de análisis separados por coma."),
            OpenApiParameter("muestra", str, description="Código exacto de la muestra."),
            OpenApiParameter("estado", str),
            OpenApiParameter("fecha_desde", str, description="Fecha YYYY-MM-DD."),
            OpenApiParameter("fecha_hasta", str, description="Fecha YYYY-MM-DD."),
            OpenApiParameter("formato", str, description="laboratorio (10 columnas y dos cabeceras, por defecto), casillas, cientifico o tecnico."),
        ],
        responses={(200, "text/csv"): None, 400: None},
    )
    def get(self, request):
        formato = request.query_params.get("formato", "laboratorio").lower()
        if formato not in ("laboratorio", "casillas", "cientifico", "tecnico"):
            return self.error(
                "formato debe ser laboratorio, casillas, cientifico o tecnico.",
                status=status.HTTP_400_BAD_REQUEST,
            )
        particulas = (
            Particula.objects.all()
            .select_related("fk_analisis", "fk_analisis__fk_muestra")
        )
        # Las relaciones de casillas se revalidan por geometría al exportar:
        # un FK histórico anterior al umbral 50 % no significa que cuente.
        particulas = particulas.order_by("fk_analisis_id", "id_particula")
        if not puede_consultar_analisis_ajeno(request.user):
            particulas = particulas.filter(fk_analisis__fk_usuario=request.user)

        analisis_id = request.query_params.get("analisis")
        if analisis_id:
            particulas = particulas.filter(fk_analisis_id=analisis_id)

        analisis_ids = request.query_params.get("analisis_ids")
        ids_validos = None
        if analisis_ids:
            partes = [parte.strip() for parte in analisis_ids.split(",")]
            if not partes or any(not parte.isdecimal() for parte in partes):
                return self.error("analisis_ids debe contener IDs numéricos separados por coma.", status=status.HTTP_400_BAD_REQUEST)
            ids_validos = [int(parte) for parte in partes]
            particulas = particulas.filter(fk_analisis_id__in=ids_validos)

        muestra_codigo = request.query_params.get("muestra")
        if muestra_codigo:
            particulas = particulas.filter(
                fk_analisis__fk_muestra__codigo__iexact=muestra_codigo
            )

        estado = request.query_params.get("estado")
        if estado:
            particulas = particulas.filter(fk_analisis__estado=estado)

        fecha_desde = request.query_params.get("fecha_desde")
        if fecha_desde:
            try:
                fecha = parse_date(fecha_desde)
            except ValueError:
                fecha = None
            if fecha is None:
                return self.error(
                    "fecha_desde inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            particulas = particulas.filter(fk_analisis__fecha_analisis__date__gte=fecha)

        fecha_hasta = request.query_params.get("fecha_hasta")
        if fecha_hasta:
            try:
                fecha = parse_date(fecha_hasta)
            except ValueError:
                fecha = None
            if fecha is None:
                return self.error(
                    "fecha_hasta inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            particulas = particulas.filter(fk_analisis__fecha_analisis__date__lte=fecha)

        response = StreamingHttpResponse(
            self._filas(particulas, formato=formato), content_type="text/csv; charset=utf-8"
        )
        nombre_csv = self._nombre_csv(
            request, analisis_id=analisis_id, analisis_ids=ids_validos,
            muestra_codigo=muestra_codigo, estado=estado,
            fecha_desde=fecha_desde, fecha_hasta=fecha_hasta,
        )
        response["Content-Disposition"] = f'attachment; filename="{nombre_csv}"'
        return response

    @staticmethod
    def _linea_cuadrado(nombre_archivo):
        """Extrae exclusivamente codigos explícitos del nombre original.

        Archivos renombrados a UUID o históricos sin nombre original no se
        asignan heurísticamente a una cuadrícula inexistente.
        """
        return codigo_cuadricula_archivo(nombre_archivo)

    @staticmethod
    def _dimensiones_caja(particula):
        """Lado mayor/menor del bbox calibrado, NO medidas físicas 3D.

        No estimar µm/px desde el área: puede proceder de una máscara y no
        equivaler al área de la caja. Sin escala almacenada, dejar vacío.
        """
        return dimensiones_caja_um(particula) or ("", "")

    @staticmethod
    def _diametro_equivalente_2d(particula):
        """Diámetro de círculo con igual área de máscara, NO diámetro 3D."""
        return diametro_equivalente_2d(particula)

    def _filas(self, particulas, *, formato="laboratorio"):
        writer = csv.writer(Echo(), delimiter=";")
        if formato == "casillas":
            columnas = list(self.COLUMNAS_CASILLAS)
        elif formato == "cientifico":
            columnas = list(self.COLUMNAS_CIENTIFICO)
        elif formato == "laboratorio":
            columnas = list(self.COLUMNAS_LABORATORIO)
        else:
            columnas = list(self.COLUMNAS)
        if formato == "laboratorio":
            grupos = list(self.GRUPOS_LABORATORIO)
            grupos[0] = "\ufeff" + grupos[0]
            yield writer.writerow(grupos)
        else:
            columnas[0] = "\ufeff" + columnas[0]
        yield writer.writerow(columnas)

        ultimo_analisis_id = None
        asignaciones = {}
        conteos = {}
        etiquetas = {}
        indices = {}
        casillas_por_analisis = []
        ultimo_archivo_id = None
        nombre_archivo_verificado = ""
        for particula in particulas.iterator():
            analisis = particula.fk_analisis
            muestra = analisis.fk_muestra
            if formato in ("laboratorio", "casillas", "cientifico") and analisis.pk != ultimo_archivo_id:
                # MEDIA guarda el nombre entregado antes de reemplazarlo por
                # UUID en almacenamiento privado. Si la migración histórica
                # no conoce el nombre, nunca lo reconstruimos del UUID.
                nombre_archivo_verificado = (MediaImagen.objects.filter(
                    fk_analisis_id=analisis.pk, tipo="ORIGINAL",
                ).values_list("nombre_original", flat=True).first()
                    or analisis.nombre_archivo_original or "")
                ultimo_archivo_id = analisis.pk
            casilla_id = None
            if formato != "laboratorio":
                if analisis.pk != ultimo_analisis_id:
                    casillas = list(Casilla.objects.filter(fk_analisis_id=analisis.pk))
                    todas_particulas = list(Particula.objects.filter(
                        fk_analisis_id=analisis.pk,
                    ).only('id_particula', 'bbox_xyxy', 'segmentacion_xy'))
                    asignaciones, conteos = asociaciones_casillas_vigentes(
                        todas_particulas, casillas,
                    )
                    etiquetas = {casilla.pk: casilla.etiqueta for casilla in casillas}
                    indices = {casilla.pk: casilla.indice for casilla in casillas}
                    casillas_por_analisis = casillas
                    ultimo_analisis_id = analisis.pk
                casilla_id = asignaciones.get(particula.pk)
            if formato in ("laboratorio", "casillas"):
                linea, cuadrado = self._linea_cuadrado(nombre_archivo_verificado)
                altura, diametro = self._dimensiones_caja(particula)
                # Formato laboratorio: 1 por detección (registro bruto).
                # Formato casillas: 0 sin casilla válida (no entra en recuentos
                # con la regla de >=50 % de superficie dentro de una casilla).
                # Sin medición de profundidad no existe volumen en cm³ fiable.
                cantidad = 0 if formato == "casillas" and casilla_id is None else 1
                fila = [
                    linea, cuadrado, cantidad,
                    particula.clase_n4, particula.clase_n3,
                    f"{altura:.3f}" if altura != "" else "",
                    f"{diametro:.3f}" if diametro != "" else "",
                    "",
                    f"{diametro / 1000:.6f}" if diametro != "" else "",
                ]
                if formato == "casillas":
                    fila.extend([
                        etiquetas[casilla_id] if casilla_id is not None else "",
                        conteos[casilla_id] if casilla_id is not None else "",
                    ])
                else:
                    fila.append(f"{altura / 1000:.6f}" if altura != "" else "")
                yield writer.writerow(fila)
                continue
            if formato == "cientifico":
                linea, cuadrante = self._linea_cuadrado(nombre_archivo_verificado)
                largo, ancho = self._dimensiones_caja(particula)
                diametro = self._diametro_equivalente_2d(particula)
                # SIN_DETECCIONES significa evaluación ejecutada sin casillas;
                # NO_CONFIGURADO/ERROR no se interpretan como cero válido.
                evaluado = bool(casillas_por_analisis) or analisis.estado_casillas == "SIN_DETECCIONES"
                yield writer.writerow([
                    analisis.fk_dataset_id or "", muestra.codigo,
                    analisis.id_analisis, nombre_archivo_verificado,
                    particula.id_particula, analisis.estado_casillas or "NO_CONFIGURADO",
                    int(casilla_id is not None) if evaluado else "",
                    casilla_id or "", indices.get(casilla_id, ""),
                    linea, cuadrante, particula.clase_n4 or "",
                    particula.clase_n3 or "",
                    json.dumps(particula.color_rgb) if particula.color_rgb is not None else "",
                    particula.fuente_color if particula.color_rgb is not None else "",
                    particula.area_um2,
                    f"{largo:.3f}" if largo != "" else "",
                    f"{ancho:.3f}" if ancho != "" else "",
                    f"{diametro:.3f}" if diametro is not None else "",
                    "", "",  # Volumen 3D no deducible sin hipótesis explícita.
                    particula.escala_um_por_pixel if particula.escala_um_por_pixel is not None else "",
                ])
                continue
            yield writer.writerow(
                [
                    muestra.codigo,
                    muestra.punto_monitoreo,
                    muestra.fecha_colecta,
                    analisis.id_analisis,
                    analisis.fecha_analisis.isoformat(),
                    analisis.modelo_version,
                    analisis.canal_led,
                    analisis.estado,
                    particula.id_particula,
                    particula.area_um2,
                    particula.perimetro_um,
                    particula.circularidad,
                    particula.convexidad,
                    particula.clase_n1,
                    particula.confianza_n1,
                    particula.clase_n2,
                    particula.confianza_n2,
                    particula.clase_n3,
                    particula.confianza_n3,
                    particula.clase_n4,
                    particula.confianza_n4,
                    json.dumps(particula.bbox_xyxy) if particula.bbox_xyxy is not None else "",
                    json.dumps(particula.segmentacion_xy) if particula.segmentacion_xy is not None else "",
                    json.dumps(particula.color_rgb) if particula.color_rgb is not None else "",
                    particula.fuente_color,
                    particula.escala_um_por_pixel if particula.escala_um_por_pixel is not None else "",
                    casilla_id or "",
                    etiquetas[casilla_id] if casilla_id is not None else "",
                    conteos[casilla_id] if casilla_id is not None else "",
                ]
            )


class DatasetExportarSeleccionView(ResultadosExportarPdfView):
    """Exporta una selección explícita y autorizada de un único lote."""

    http_method_names = ["post", "options"]
    parser_classes = [JSONParser]
    content_negotiation_class = DocumentoContentNegotiation
    MAX_PARTICULAS = 10000

    @extend_schema(
        tags=["Datasets de análisis"],
        summary="Exportar detecciones seleccionadas de un dataset en CSV o PDF",
        operation_id="datasets_analisis_exportar_seleccion",
        parameters=[],
        request={"application/json": {
            "type": "object",
            "required": ["formato", "particula_ids"],
            "additionalProperties": False,
            "properties": {
                "formato": {"type": "string", "enum": ["csv", "pdf"]},
                "particula_ids": {
                    "type": "array", "minItems": 1, "maxItems": MAX_PARTICULAS,
                    "uniqueItems": True,
                    "items": {"type": "integer", "minimum": 1},
                },
            },
        }},
        responses={
            (200, "text/csv"): OpenApiTypes.BINARY,
            (200, "application/pdf"): OpenApiTypes.BINARY,
            400: None, 404: None, 503: None,
        },
    )
    def post(self, request, pk):
        datos = request.data
        if not isinstance(datos, dict) or set(datos) != {"formato", "particula_ids"}:
            return self.error(
                "Se esperaba un objeto JSON con formato y particula_ids.",
                status=status.HTTP_400_BAD_REQUEST,
            )
        formato = datos["formato"]
        if formato not in ("csv", "pdf"):
            return self.error("formato debe ser csv o pdf.", status=status.HTTP_400_BAD_REQUEST)
        ids = datos["particula_ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= self.MAX_PARTICULAS:
            return self.error(
                f"particula_ids debe contener entre 1 y {self.MAX_PARTICULAS} IDs.",
                status=status.HTTP_400_BAD_REQUEST,
            )
        if any(type(id_particula) is not int or id_particula <= 0 for id_particula in ids):
            return self.error(
                "particula_ids debe contener enteros positivos, sin booleanos.",
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(set(ids)) != len(ids):
            return self.error(
                "particula_ids no debe contener IDs duplicados.",
                status=status.HTTP_400_BAD_REQUEST,
            )

        lotes = Dataset.objects.filter(fk_muestra__isnull=False)
        if not puede_consultar_analisis_ajeno(request.user):
            lotes = lotes.filter(fk_usuario=request.user)
        lote = get_object_or_404(lotes, pk=pk)
        # Un entero JSON mayor que el rango SQL no puede identificar una fila.
        # Evitar que el adaptador de la base de datos lo convierta en un error 500.
        if any(id_particula > 2**63 - 1 for id_particula in ids):
            return self.error("Detecciones no encontradas.", status=status.HTTP_404_NOT_FOUND)
        visibles = Analisis.objects.filter(
            fk_dataset=lote, fk_muestra_id=lote.fk_muestra_id,
            fk_usuario_id=lote.fk_usuario_id,
        )
        particulas = Particula.objects.filter(
            pk__in=ids, fk_analisis__in=visibles,
        ).select_related("fk_analisis", "fk_analisis__fk_muestra").order_by(
            "fk_analisis_id", "id_particula",
        )
        seleccion = list(particulas.values_list("pk", "fk_analisis_id"))
        # Fallar como conjunto: no revelar qué ID falta ni exportar una parte.
        if len(seleccion) != len(ids):
            return self.error("Detecciones no encontradas.", status=status.HTTP_404_NOT_FOUND)
        ids_analisis = {id_analisis for _, id_analisis in seleccion}
        if formato == "csv":
            nombre_base = ResultadosExportarView._nombre_csv(
                request, analisis_ids=ids_analisis,
            )[:-4]
            nombre_archivo = f"{nombre_base}_seleccion-{len(ids)}.csv"
            respuesta = StreamingHttpResponse(
                ResultadosExportarView()._filas(particulas),
                content_type="text/csv; charset=utf-8",
            )
            respuesta["Content-Disposition"] = f'attachment; filename="{nombre_archivo}"'
            respuesta["Cache-Control"] = "private, no-store"
            respuesta["X-Content-Type-Options"] = "nosniff"
            return respuesta

        # Todas las partículas equivalen al PDF legacy, incluidas las imágenes
        # sin detecciones y la elección habitual de sus miniaturas.
        ids_pdf = None
        if Particula.objects.filter(fk_analisis__in=visibles).count() != len(ids):
            visibles = visibles.filter(pk__in=ids_analisis)
            ids_pdf = set(ids)
        analisis = list(visibles.select_related(
            "fk_muestra",
        ).prefetch_related("particulas", "casillas", "archivos_media").order_by("id_analisis"))
        nombre_pdf = None
        if ids_pdf is not None:
            codigo = slugify(analisis[0].fk_muestra.codigo)[:65] or "muestra"
            nombre_pdf = (
                f"microplastscan-reporte-{codigo}-dataset-{lote.pk}-seleccion-{len(ids)}.pdf"
            )
        return self._respuesta_informe(
            analisis, id_lote=lote.pk, particula_ids=ids_pdf,
            nombre_archivo=nombre_pdf,
        )


class UsuarioAdminListCreateView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], responses=UsuarioSerializer(many=True))
    def get(self, request):
        usuarios = Usuario.objects.select_related("fk_rol").order_by("nombres", "apellidos")
        return self.paginate(request, UsuarioSerializer(usuarios, many=True).data)

    @extend_schema(tags=["Administración"], request=UsuarioAdminCreateSerializer, responses={201: UsuarioSerializer})
    def post(self, request):
        serializer = UsuarioAdminCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        usuario = serializer.save()
        return self.response(UsuarioSerializer(usuario).data, status=status.HTTP_201_CREATED)


class UsuarioAdminDetailView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], request=UsuarioAdminUpdateSerializer, responses=UsuarioSerializer)
    def patch(self, request, pk):
        usuario = get_object_or_404(Usuario.objects.select_related("fk_rol"), pk=pk)
        serializer = UsuarioAdminUpdateSerializer(usuario, data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        datos = serializer.validated_data
        if usuario.pk == request.user.pk and not datos["activo"]:
            return self.error("No puedes desactivar tu propia cuenta.", status=status.HTTP_400_BAD_REQUEST)
        if usuario.fk_rol.nombre == "ADMINISTRADOR" and usuario.activo:
            pierde_admin = datos["rol"] != "ADMINISTRADOR" or not datos["activo"]
            otros = Usuario.objects.filter(fk_rol__nombre="ADMINISTRADOR", activo=True).exclude(pk=usuario.pk).exists()
            if pierde_admin and not otros:
                return self.error("Debe existir al menos un administrador activo.", status=status.HTTP_400_BAD_REQUEST)
        return self.response(UsuarioSerializer(serializer.save()).data)


class DatasetListCreateView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], responses=DatasetSerializer(many=True))
    def get(self, request):
        # Endpoint histórico exclusivo del ZIP de entrenamiento. Los lotes
        # DATASETM del monitoreo se consultan por /datasets-analisis/.
        datasets = Dataset.objects.filter(fk_muestra__isnull=True).select_related(
            "fk_usuario"
        ).order_by("-fecha_creacion")
        serializer = DatasetSerializer(datasets, many=True, context={"request": request})
        return self.paginate(request, serializer.data)

    @extend_schema(tags=["Administración"], request=DatasetSerializer, responses={201: DatasetSerializer})
    def post(self, request):
        serializer = DatasetSerializer(data=request.data, context={"request": request})
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        dataset = serializer.save(
            fk_usuario=request.user,
            total_imagenes=serializer.context["total_imagenes"],
        )
        return self.response(
            DatasetSerializer(dataset, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class EntrenamientoListCreateView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], responses=EntrenamientoSerializer(many=True))
    def get(self, request):
        entrenamientos = Entrenamiento.objects.select_related("fk_dataset")
        serializer = EntrenamientoSerializer(entrenamientos, many=True, context={"request": request})
        return self.paginate(request, serializer.data)

    @extend_schema(tags=["Administración"], request=EntrenamientoCreateSerializer, responses={202: EntrenamientoSerializer})
    def post(self, request):
        if Entrenamiento.objects.filter(estado__in=("EN_COLA", "ENTRENANDO")).exists():
            return self.error("Ya existe un entrenamiento en ejecución.", status=status.HTTP_409_CONFLICT)
        serializer = EntrenamientoCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        dataset = serializer.validated_data["fk_dataset"]
        entrenamiento = Entrenamiento.objects.create(
            fk_dataset=dataset,
            fk_usuario=request.user,
            version=f"yolo11m-mp-{dataset.version}",
            epocas_totales=serializer.validated_data["epocas"],
        )
        entrenamiento.version = f"yolo11m-mp-{entrenamiento.pk}"
        entrenamiento.save(update_fields=["version"])
        iniciar_entrenamiento(entrenamiento)
        return self.response(
            EntrenamientoSerializer(entrenamiento, context={"request": request}).data,
            status=status.HTTP_202_ACCEPTED,
        )


class EntrenamientoDetailView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], responses=EntrenamientoSerializer)
    def get(self, request, pk):
        entrenamiento = get_object_or_404(
            Entrenamiento.objects.select_related("fk_dataset"), pk=pk
        )
        return self.response(EntrenamientoSerializer(entrenamiento, context={"request": request}).data)


class EntrenamientoActivarView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], request=None, responses=EntrenamientoSerializer)
    def post(self, request, pk):
        entrenamiento = get_object_or_404(Entrenamiento, pk=pk)
        try:
            activar_entrenamiento(entrenamiento)
        except ValueError as exc:
            return self.error(str(exc), status=status.HTTP_400_BAD_REQUEST)
        return self.response(EntrenamientoSerializer(entrenamiento, context={"request": request}).data)


class ModeloImportarView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(
        tags=["Administración"],
        summary="Subir un checkpoint YOLO .pt sin activarlo",
        request=ModeloImportarSerializer,
        responses={201: EntrenamientoSerializer, 400: None, 403: None},
    )
    def post(self, request):
        serializer = ModeloImportarSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        try:
            entrenamiento = registrar_modelo_importado(
                usuario=request.user,
                archivo=serializer.validated_data["archivo"],
                nombre=serializer.validated_data.get(
                    "nombre", f"Modelo {serializer.validated_data['version']}"
                ),
                version=serializer.validated_data["version"],
            )
        except ValueError as exc:
            return self.error(str(exc), status=status.HTTP_400_BAD_REQUEST)
        return self.response(
            EntrenamientoSerializer(entrenamiento, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ModelosCatalogoView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(
        tags=["Administración", "Modelos de inferencia"],
        operation_id="admin_modelos_catalogo",
        summary="Catálogo de modelos YOLO ya entrenados (predeterminado y checkpoints .pt)",
        responses={200: ModeloCatalogoSerializer(many=True)},
    )
    def get(self, request):
        return self.response(catalogo_modelos())


class ModeloCatalogoDetalleView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(
        tags=["Administración", "Modelos de inferencia"],
        operation_id="admin_modelo_editar",
        summary="Cambiar nombre o versión sin alterar el archivo de pesos ni el historial",
        request=ModeloMetadatosActualizarSerializer,
        responses={200: ModeloCatalogoSerializer, 400: None, 404: None},
    )
    def patch(self, request, modelo_id):
        # Valida el ID incluso si el JSON es incorrecto; retorna 404 en esos casos.
        modelo_por_id(modelo_id)
        serializer = ModeloMetadatosActualizarSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        try:
            resultado = editar_modelo(modelo_id, serializer.validated_data)
        except ValueError as exc:
            return self.error(str(exc), status=status.HTTP_400_BAD_REQUEST)
        return self.response(resultado)


class ModeloCatalogoActivarView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(
        tags=["Administración", "Modelos de inferencia"],
        operation_id="admin_modelo_activar",
        summary="Seleccionar un checkpoint para los próximos análisis de Celery",
        request=None,
        responses={200: ModeloCatalogoSerializer, 400: None, 404: None},
    )
    def post(self, request, modelo_id):
        try:
            resultado = activar_modelo(modelo_id)
        except ValueError as exc:
            return self.error(str(exc), status=status.HTTP_400_BAD_REQUEST)
        return self.response(resultado)


class ModeloActualView(StandardAPIView):
    permission_classes = [EsAdministrador]

    @extend_schema(tags=["Administración"], responses={200: None})
    def get(self, request):
        info, activo = modelo_en_uso()
        return self.response({
            "id": info["id"],
            "nombre": info["nombre"],
            "disponible": info["disponible"],
            "version": info["version"],
            "ruta": activo.ruta_modelo.name if activo else str(settings.MODEL_PATH),
            "imagen_size": settings.MODEL_IMAGE_SIZE,
            "confianza": settings.MODEL_CONFIDENCE,
            "um_por_pixel": settings.UM_POR_PIXEL,
            "entrenamiento_activo": activo.pk if activo else None,
            "metricas": activo.metricas if activo else {},
            "origen": info["origen"],
        })
