from rest_framework.permissions import BasePermission


class EsAdministrador(BasePermission):
    message = "Solo los administradores pueden realizar esta acción."

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.fk_rol.nombre == "ADMINISTRADOR"
        )
