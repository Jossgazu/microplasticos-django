from decimal import Decimal

from rest_framework import serializers
from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer as SimpleJWTTokenObtainPairSerializer,
)

from .models import Analisis, Muestra, Particula, Usuario


class UsuarioSerializer(serializers.ModelSerializer):
    rol = serializers.CharField(source="fk_rol.nombre", read_only=True)

    class Meta:
        model = Usuario
        fields = (
            "id_usuario",
            "username",
            "email",
            "nombres",
            "apellidos",
            "rol",
        )


class TokenObtainPairSerializer(SimpleJWTTokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["username"] = user.username
        token["nombres"] = user.nombres
        token["apellidos"] = user.apellidos
        token["rol"] = user.fk_rol.nombre
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        data["user"] = UsuarioSerializer(self.user).data
        return data


class MuestraSerializer(serializers.ModelSerializer):
    total_analisis = serializers.IntegerField(source="analisis.count", read_only=True)

    class Meta:
        model = Muestra
        fields = (
            "id_muestra",
            "codigo",
            "punto_monitoreo",
            "latitud",
            "longitud",
            "fecha_colecta",
            "observaciones",
            "fecha_registro",
            "total_analisis",
        )
        read_only_fields = ("id_muestra", "fecha_registro", "total_analisis")


class MuestraResumenSerializer(serializers.ModelSerializer):
    class Meta:
        model = Muestra
        fields = ("id_muestra", "codigo", "punto_monitoreo", "fecha_colecta")


class ParticulaSerializer(serializers.ModelSerializer):
    area_um2 = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )
    perimetro_um = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )

    class Meta:
        model = Particula
        fields = "__all__"
        read_only_fields = ("id_particula",)


class AnalisisSerializer(serializers.ModelSerializer):
    muestra = MuestraResumenSerializer(source="fk_muestra", read_only=True)
    total_particulas = serializers.IntegerField(source="particulas.count", read_only=True)
    particulas = ParticulaSerializer(many=True, read_only=True)
    ruta_imagen_original = serializers.SerializerMethodField()
    ruta_imagen_segmentada = serializers.SerializerMethodField()

    class Meta:
        model = Analisis
        fields = (
            "id_analisis",
            "muestra",
            "modelo_version",
            "id_tarea",
            "fecha_analisis",
            "ruta_imagen_original",
            "ruta_imagen_segmentada",
            "canal_led",
            "tiempo_procesamiento_s",
            "estado",
            "total_particulas",
            "particulas",
        )
        read_only_fields = fields

    def _file_url(self, archivo):
        if not archivo:
            return None
        try:
            url = archivo.url
        except ValueError:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(url) if request else url

    def get_ruta_imagen_original(self, obj):
        return self._file_url(obj.ruta_imagen_original)

    def get_ruta_imagen_segmentada(self, obj):
        return self._file_url(obj.ruta_imagen_segmentada)


class AnalisisCreateSerializer(serializers.ModelSerializer):
    muestra = serializers.PrimaryKeyRelatedField(
        queryset=Muestra.objects.all(), source="fk_muestra"
    )
    imagen = serializers.FileField(write_only=True, source="ruta_imagen_original")

    class Meta:
        model = Analisis
        fields = ("muestra", "modelo_version", "canal_led", "imagen")

    def validate_muestra(self, muestra):
        request = self.context.get("request")
        if request and muestra.fk_usuario_id != request.user.id_usuario:
            raise serializers.ValidationError(
                "La muestra no pertenece al usuario autenticado."
            )
        return muestra

    def validate_imagen(self, imagen):
        tipos_permitidos = {"image/jpeg", "image/png", "image/webp"}
        content_type = getattr(imagen, "content_type", None)
        if content_type and content_type not in tipos_permitidos:
            raise serializers.ValidationError(
                "Formato no permitido. Use JPEG, PNG o WebP."
            )
        if imagen.size > 10 * 1024 * 1024:
            raise serializers.ValidationError(
                "La imagen no puede superar los 10 MB."
            )
        return imagen
