from django.urls import path

from .views import (
    AnalisisDetailView,
    AnalisisListCreateView,
    AnalisisReporteView,
    CerrarSesionView,
    DatasetListCreateView,
    EntrenamientoActivarView,
    EntrenamientoDetailView,
    EntrenamientoListCreateView,
    ModeloActualView,
    ModeloImportarView,
    MuestraListCreateView,
    PerfilView,
    RegistroView,
    ResultadosExportarView,
    TokenObtainView,
    TokenRefreshView,
    UsuarioAdminDetailView,
    UsuarioAdminListCreateView,
)

app_name = "api"

urlpatterns = [
    path("auth/registro/", RegistroView.as_view(), name="registro"),
    path("auth/token/", TokenObtainView.as_view(), name="token"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/perfil/", PerfilView.as_view(), name="perfil"),
    path("auth/cerrar-sesion/", CerrarSesionView.as_view(), name="cerrar-sesion"),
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
    path("admin/usuarios/", UsuarioAdminListCreateView.as_view(), name="admin-usuarios"),
    path("admin/usuarios/<int:pk>/", UsuarioAdminDetailView.as_view(), name="admin-usuario-detail"),
    path("admin/datasets/", DatasetListCreateView.as_view(), name="admin-datasets"),
    path("admin/entrenamientos/", EntrenamientoListCreateView.as_view(), name="admin-entrenamientos"),
    path("admin/entrenamientos/<int:pk>/", EntrenamientoDetailView.as_view(), name="admin-entrenamiento-detail"),
    path("admin/entrenamientos/<int:pk>/activar/", EntrenamientoActivarView.as_view(), name="admin-entrenamiento-activar"),
    path("admin/modelo/", ModeloActualView.as_view(), name="admin-modelo"),
    path("admin/modelos/importar/", ModeloImportarView.as_view(), name="admin-modelos-importar"),
]
