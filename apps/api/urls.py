from django.urls import path

from .views import (
    AnalisisDetailView,
    AnalisisListCreateView,
    AnalisisReporteView,
    MuestraListCreateView,
    ResultadosExportarView,
    TokenObtainView,
    TokenRefreshView,
)

app_name = "api"

urlpatterns = [
    path("auth/token/", TokenObtainView.as_view(), name="token"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("muestras/", MuestraListCreateView.as_view(), name="muestras"),
    path("analisis/", AnalisisListCreateView.as_view(), name="analisis"),
    path("analisis/<int:pk>/", AnalisisDetailView.as_view(), name="analisis-detail"),
    path(
        "analisis/<int:pk>/reporte/",
        AnalisisReporteView.as_view(),
        name="analisis-reporte",
    ),
    path(
        "resultados/exportar/",
        ResultadosExportarView.as_view(),
        name="resultados-exportar",
    ),
]
