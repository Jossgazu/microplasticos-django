import csv
import json

from django.db.models import Avg, Count, Max, Sum
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework_api.views import StandardAPIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer

from .models import Analisis, Muestra, Particula
from .serializers import (
    AnalisisCreateSerializer,
    AnalisisSerializer,
    MuestraSerializer,
    TokenObtainPairSerializer,
)


def formato_errores(serializer):
    return json.dumps(serializer.errors, ensure_ascii=False, default=str)


def redondear(valor, decimales=2):
    return round(float(valor), decimales) if valor is not None else None


class TokenObtainView(StandardAPIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = TokenObtainPairSerializer(
            data=request.data, context={"request": request}
        )
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_401_UNAUTHORIZED)
        return self.response(serializer.validated_data)


class TokenRefreshView(StandardAPIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = TokenRefreshSerializer(data=request.data)
        try:
            valido = serializer.is_valid()
        except TokenError as exc:
            return self.error(str(exc), status=status.HTTP_401_UNAUTHORIZED)
        if not valido:
            return self.error(formato_errores(serializer), status=status.HTTP_401_UNAUTHORIZED)
        return self.response(serializer.validated_data)


class MuestraListCreateView(StandardAPIView):
    permission_classes = [IsAuthenticated]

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
            fecha = parse_date(fecha_desde)
            if fecha is None:
                return self.error(
                    "fecha_desde inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            muestras = muestras.filter(fecha_colecta__gte=fecha)

        fecha_hasta = request.query_params.get("fecha_hasta")
        if fecha_hasta:
            fecha = parse_date(fecha_hasta)
            if fecha is None:
                return self.error(
                    "fecha_hasta inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            muestras = muestras.filter(fecha_colecta__lte=fecha)

        serializer = MuestraSerializer(muestras, many=True)
        return self.paginate(request, serializer.data)

    def post(self, request):
        serializer = MuestraSerializer(data=request.data)
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)
        muestra = serializer.save(fk_usuario=request.user)
        return self.response(
            MuestraSerializer(muestra).data, status=status.HTTP_201_CREATED
        )


class AnalisisListCreateView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        analisis = (
            Analisis.objects.filter(fk_usuario=request.user)
            .select_related("fk_muestra")
            .prefetch_related("particulas")
            .order_by("-fecha_analisis")
        )

        estado = request.query_params.get("estado")
        if estado:
            analisis = analisis.filter(estado=estado)

        muestra = request.query_params.get("muestra")
        if muestra:
            analisis = analisis.filter(fk_muestra_id=muestra)

        fecha_desde = request.query_params.get("fecha_desde")
        if fecha_desde:
            fecha = parse_date(fecha_desde)
            if fecha is None:
                return self.error(
                    "fecha_desde inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            analisis = analisis.filter(fecha_analisis__date__gte=fecha)

        fecha_hasta = request.query_params.get("fecha_hasta")
        if fecha_hasta:
            fecha = parse_date(fecha_hasta)
            if fecha is None:
                return self.error(
                    "fecha_hasta inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            analisis = analisis.filter(fecha_analisis__date__lte=fecha)

        serializer = AnalisisSerializer(
            analisis, many=True, context={"request": request}
        )
        return self.paginate(request, serializer.data)

    def post(self, request):
        serializer = AnalisisCreateSerializer(
            data=request.data, context={"request": request}
        )
        if not serializer.is_valid():
            return self.error(formato_errores(serializer), status=status.HTTP_400_BAD_REQUEST)

        analisis = serializer.save(fk_usuario=request.user, estado="EN_COLA")
        return self.response(
            AnalisisSerializer(analisis, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class AnalisisDetailView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        analisis = get_object_or_404(
            Analisis.objects.select_related("fk_muestra").prefetch_related("particulas"),
            pk=pk,
            fk_usuario=request.user,
        )
        serializer = AnalisisSerializer(analisis, context={"request": request})
        return self.response(serializer.data)


class AnalisisReporteView(StandardAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        analisis = get_object_or_404(
            Analisis.objects.select_related("fk_muestra"),
            pk=pk,
            fk_usuario=request.user,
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


class Echo:
    def write(self, value):
        return value


class ResultadosExportarView(StandardAPIView):
    permission_classes = [IsAuthenticated]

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
    )

    def get(self, request):
        particulas = (
            Particula.objects.filter(fk_analisis__fk_usuario=request.user)
            .select_related("fk_analisis", "fk_analisis__fk_muestra")
            .order_by("fk_analisis_id", "id_particula")
        )

        analisis_id = request.query_params.get("analisis")
        if analisis_id:
            particulas = particulas.filter(fk_analisis_id=analisis_id)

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
            fecha = parse_date(fecha_desde)
            if fecha is None:
                return self.error(
                    "fecha_desde inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            particulas = particulas.filter(fk_analisis__fecha_analisis__date__gte=fecha)

        fecha_hasta = request.query_params.get("fecha_hasta")
        if fecha_hasta:
            fecha = parse_date(fecha_hasta)
            if fecha is None:
                return self.error(
                    "fecha_hasta inválida. Use el formato YYYY-MM-DD.",
                    status=status.HTTP_400_BAD_REQUEST,
                )
            particulas = particulas.filter(fk_analisis__fecha_analisis__date__lte=fecha)

        response = StreamingHttpResponse(
            self._filas(particulas), content_type="text/csv; charset=utf-8"
        )
        response["Content-Disposition"] = 'attachment; filename="resultados.csv"'
        return response

    def _filas(self, particulas):
        writer = csv.writer(Echo(), delimiter=";")
        columnas = list(self.COLUMNAS)
        columnas[0] = "\ufeff" + columnas[0]
        yield writer.writerow(columnas)

        for particula in particulas.iterator():
            analisis = particula.fk_analisis
            muestra = analisis.fk_muestra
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
                ]
            )
