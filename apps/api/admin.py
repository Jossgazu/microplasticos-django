from django.contrib import admin

from .models import (
    Analisis,
    Dataset,
    Entrenamiento,
    Imagen,
    Muestra,
    Particula,
    Rol,
    Usuario,
)


@admin.register(Rol)
class RolAdmin(admin.ModelAdmin):
    list_display = ("id_rol", "nombre", "descripcion")
    search_fields = ("nombre", "descripcion")


@admin.register(Usuario)
class UsuarioAdmin(admin.ModelAdmin):
    list_display = (
        "id_usuario",
        "username",
        "email",
        "fk_rol",
        "activo",
        "is_staff",
        "is_superuser",
        "fecha_registro",
    )
    list_filter = ("fk_rol", "activo", "is_staff", "is_superuser")
    search_fields = ("username", "email", "nombres", "apellidos")
    list_select_related = ("fk_rol",)
    readonly_fields = ("last_login", "fecha_registro")
    exclude = ("password",)
    filter_horizontal = ("groups", "user_permissions")
    ordering = ("-fecha_registro",)

    def has_add_permission(self, request):
        # La creación usa createsuperuser o la API para validar y hashear la clave.
        return False


@admin.register(Dataset)
class DatasetAdmin(admin.ModelAdmin):
    list_display = (
        "id_dataset",
        "fk_muestra",
        "nombre",
        "version",
        "fk_usuario",
        "total_imagenes",
        "fecha_creacion",
    )
    list_filter = ("fecha_creacion",)
    search_fields = ("nombre", "version", "fk_usuario__username", "fk_muestra__codigo")
    list_select_related = ("fk_usuario", "fk_muestra")
    readonly_fields = ("fecha_creacion",)


@admin.register(Entrenamiento)
class EntrenamientoAdmin(admin.ModelAdmin):
    list_display = (
        "id_entrenamiento",
        "version",
        "fk_dataset",
        "fk_usuario",
        "estado",
        "epoca_actual",
        "epocas_totales",
        "activo",
        "fecha_inicio",
    )
    list_filter = ("estado", "activo", "fecha_inicio")
    search_fields = ("version", "fk_dataset__nombre", "fk_usuario__username")
    list_select_related = ("fk_dataset", "fk_usuario")
    readonly_fields = ("fecha_inicio", "fecha_fin")


@admin.register(Imagen)
class ImagenAdmin(admin.ModelAdmin):
    list_display = (
        "id_imagen",
        "fk_dataset",
        "etiqueta_n1",
        "etiqueta_n2",
        "etiqueta_n3",
        "etiqueta_n4",
        "fuente",
        "fecha_carga",
    )
    list_filter = ("etiqueta_n1", "etiqueta_n3", "etiqueta_n4", "fuente")
    search_fields = ("hash_sha256", "fk_dataset__nombre", "ruta_archivo")
    list_select_related = ("fk_dataset",)
    readonly_fields = ("fecha_carga",)


@admin.register(Muestra)
class MuestraAdmin(admin.ModelAdmin):
    list_display = (
        "id_muestra",
        "codigo",
        "fk_usuario",
        "punto_monitoreo",
        "fecha_colecta",
        "fecha_registro",
    )
    list_filter = ("fecha_colecta", "fecha_registro")
    search_fields = ("codigo", "punto_monitoreo", "fk_usuario__username")
    list_select_related = ("fk_usuario",)
    readonly_fields = ("fecha_registro",)


@admin.register(Analisis)
class AnalisisAdmin(admin.ModelAdmin):
    list_display = (
        "id_analisis",
        "fk_dataset",
        "fk_muestra",
        "fk_usuario",
        "modelo_version",
        "estado",
        "canal_led",
        "fecha_analisis",
    )
    list_filter = ("estado", "canal_led", "fecha_analisis")
    search_fields = (
        "fk_dataset__nombre",
        "fk_muestra__codigo",
        "fk_usuario__username",
        "modelo_version",
        "id_tarea",
    )
    list_select_related = ("fk_dataset", "fk_muestra", "fk_usuario")
    readonly_fields = ("fecha_analisis",)


@admin.register(Particula)
class ParticulaAdmin(admin.ModelAdmin):
    list_display = (
        "id_particula",
        "fk_analisis",
        "clase_n1",
        "clase_n2",
        "clase_n3",
        "clase_n4",
        "area_um2",
        "confianza_n4",
    )
    list_filter = ("clase_n1", "clase_n2", "clase_n3", "clase_n4")
    search_fields = ("fk_analisis__fk_muestra__codigo", "fk_analisis__id_analisis")
    list_select_related = ("fk_analisis", "fk_analisis__fk_muestra")
