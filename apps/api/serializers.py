import hashlib
from decimal import Decimal

from django.contrib.auth.password_validation import validate_password
from django.db.models import Q
from drf_spectacular.utils import extend_schema_field
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers
from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer as SimpleJWTTokenObtainPairSerializer,
)

from .models import (
    Analisis,
    Casilla,
    Dataset,
    Entrenamiento,
    MediaImagen,
    Muestra,
    Particula,
    Rol,
    Usuario,
)
from .services.casillas import asociaciones_casillas_vigentes
from .services.entrenamiento import DatasetInvalidoError, inspeccionar_dataset


class UsuarioSerializer(serializers.ModelSerializer):
    rol = serializers.CharField(source="fk_rol.nombre", read_only=True)
    nombre_completo = serializers.SerializerMethodField()

    class Meta:
        model = Usuario
        fields = (
            "id_usuario",
            "username",
            "email",
            "nombres",
            "apellidos",
            "nombre_completo",
            "rol",
            "activo",
            "fecha_registro",
        )

    @extend_schema_field(serializers.CharField)
    def get_nombre_completo(self, obj):
        return f"{obj.nombres} {obj.apellidos}".strip()


class RegistroSerializer(serializers.Serializer):
    nombre_completo = serializers.CharField(max_length=160, write_only=True)
    email = serializers.EmailField(max_length=120, write_only=True)
    password = serializers.CharField(
        min_length=8, max_length=128, write_only=True, style={"input_type": "password"}
    )

    def validate_nombre_completo(self, valor):
        if not valor.strip():
            raise serializers.ValidationError("El nombre completo es obligatorio.")
        return " ".join(valor.split())

    def validate_email(self, valor):
        email = valor.lower()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise serializers.ValidationError("Ya existe una cuenta con este correo.")
        return email

    def validate_password(self, valor):
        validate_password(valor)
        return valor

    def validate(self, attrs):
        # Los campos adicionales no deben ignorarse silenciosamente. Esto
        # evita que un formulario manipulado parezca capaz de asignar roles,
        # flags de Django o el ID de otro usuario (mass assignment).
        desconocidos = set(self.initial_data) - set(self.fields)
        if desconocidos:
            raise serializers.ValidationError({
                "campos": f"No se permiten campos adicionales: {', '.join(sorted(desconocidos))}."
            })
        return attrs

    def create(self, validated_data):
        nombre = validated_data["nombre_completo"]
        nombres, separador, apellidos = nombre.partition(" ")
        email = validated_data["email"]
        prefijo = email.split("@", maxsplit=1)[0][:41]
        huella = hashlib.sha256(email.encode("utf-8")).hexdigest()[:8]
        rol, _ = Rol.objects.get_or_create(
            nombre="INVESTIGADOR",
            defaults={"descripcion": "Gestiona muestras y ejecuta análisis."},
        )
        return Usuario.objects.create_user(
            username=f"{prefijo}-{huella}",
            email=email,
            password=validated_data["password"],
            nombres=nombres,
            apellidos=apellidos if separador else "",
            fk_rol=rol,
        )

    def to_representation(self, instance):
        return UsuarioSerializer(instance).data


class AutenticacionSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)
    refresh = serializers.CharField(read_only=True)
    user = UsuarioSerializer(read_only=True)


class TokenObtainPairSerializer(SimpleJWTTokenObtainPairSerializer):
    username = serializers.CharField(required=False)
    email = serializers.CharField(required=False, write_only=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields[self.username_field].required = False

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["username"] = user.username
        token["nombres"] = user.nombres
        token["apellidos"] = user.apellidos
        token["rol"] = user.fk_rol.nombre
        return token

    def validate(self, attrs):
        desconocidos = set(self.initial_data) - set(self.fields)
        if desconocidos:
            raise serializers.ValidationError({
                "campos": f"No se permiten campos adicionales: {', '.join(sorted(desconocidos))}."
            })
        identificador = attrs.get("email") or attrs.get("username")
        if not identificador:
            raise serializers.ValidationError(
                {"email": "Debe indicar el correo o el nombre de usuario."}
            )
        usuario = Usuario.objects.filter(
            Q(username=identificador) | Q(email__iexact=identificador)
        ).first()
        # SimpleJWT exige username incluso si no existe el usuario. Sin este
        # campo se producía KeyError y HTTP 500 ante un correo desconocido.
        # La autenticación debe responder 401 y nunca revelar si existe la cuenta.
        attrs["username"] = usuario.username if usuario is not None else identificador
        data = super().validate(attrs)
        data["user"] = UsuarioSerializer(self.user).data
        return data


class CerrarSesionSerializer(serializers.Serializer):
    refresh = serializers.CharField(write_only=True)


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


class MuestraAdminActualizarSerializer(serializers.ModelSerializer):
    """Campos editables de un lote de análisis, sin cambiar propietario ni imágenes."""

    class Meta:
        model = Muestra
        fields = (
            "codigo", "punto_monitoreo", "fecha_colecta",
            "latitud", "longitud", "observaciones",
        )

    def validate(self, attrs):
        desconocidos = set(self.initial_data) - set(self.fields)
        if desconocidos:
            raise serializers.ValidationError({
                "campos": f"No se pueden editar: {', '.join(sorted(desconocidos))}."
            })
        if not attrs:
            raise serializers.ValidationError("Indica al menos un campo para actualizar.")
        return attrs


class MuestraResumenSerializer(serializers.ModelSerializer):
    class Meta:
        model = Muestra
        fields = ("id_muestra", "codigo", "punto_monitoreo", "fecha_colecta")


class DatasetAnalisisUsuarioSerializer(serializers.Serializer):
    id_usuario = serializers.IntegerField()
    username = serializers.CharField()
    nombre_completo = serializers.CharField()
    email = serializers.EmailField()


class DatasetAnalisisEstadosSerializer(serializers.Serializer):
    EN_COLA = serializers.IntegerField()
    EN_PROCESO = serializers.IntegerField()
    COMPLETADO = serializers.IntegerField()
    ERROR = serializers.IntegerField()


class DatasetAnalisisImagenRecienteSerializer(serializers.Serializer):
    id_analisis = serializers.IntegerField()
    estado = serializers.CharField()
    fecha_analisis = serializers.DateTimeField()
    ruta_imagen_original = serializers.URLField(allow_null=True)
    ruta_imagen_segmentada = serializers.URLField(allow_null=True)


class DatasetAnalisisResumenSerializer(serializers.Serializer):
    """Dataset de análisis = Muestra, diferente del Dataset ZIP de entrenamiento."""
    id_dataset = serializers.IntegerField()
    nombre = serializers.CharField()
    version = serializers.CharField()

    id_muestra = serializers.IntegerField()
    codigo = serializers.CharField()
    punto_monitoreo = serializers.CharField()
    latitud = serializers.DecimalField(max_digits=9, decimal_places=6, allow_null=True)
    longitud = serializers.DecimalField(max_digits=9, decimal_places=6, allow_null=True)
    fecha_colecta = serializers.DateField()
    observaciones = serializers.CharField(allow_blank=True, allow_null=True)
    fecha_registro = serializers.DateTimeField()
    total_imagenes = serializers.IntegerField()
    total_analisis = serializers.IntegerField()
    total_particulas = serializers.IntegerField()
    estado = serializers.CharField()
    estados = DatasetAnalisisEstadosSerializer()
    ultima_fecha = serializers.DateTimeField(allow_null=True)
    preview_url = serializers.URLField(allow_null=True)
    imagen_reciente = DatasetAnalisisImagenRecienteSerializer(allow_null=True)
    usuario = DatasetAnalisisUsuarioSerializer()


class DatasetAnalisisImagenSerializer(serializers.Serializer):
    id_analisis = serializers.IntegerField()
    id_dataset = serializers.IntegerField()
    estado = serializers.CharField()
    modelo_version = serializers.CharField()
    canal_led = serializers.CharField()
    fecha_analisis = serializers.DateTimeField()
    fecha_inicio_procesamiento = serializers.DateTimeField(allow_null=True)
    fecha_fin_procesamiento = serializers.DateTimeField(allow_null=True)
    tiempo_procesamiento_s = serializers.DecimalField(max_digits=6, decimal_places=2, allow_null=True)
    error_procesamiento = serializers.CharField(allow_blank=True)
    total_particulas = serializers.IntegerField()
    ruta_imagen_original = serializers.URLField(allow_null=True)
    ruta_imagen_segmentada = serializers.URLField(allow_null=True)


class DatasetAnalisisDetalleSerializer(DatasetAnalisisResumenSerializer):
    analisis = DatasetAnalisisImagenSerializer(many=True)


class ParticulaColorRevisionSerializer(serializers.Serializer):
    color = serializers.ChoiceField(choices=(
        "TRANSPARENTE", "MARRON", "AZUL", "ROJO", "VERDE",
        "AMARILLO", "NEGRO", "BLANCO", "GRIS", "CIAN", "MAGENTA",
        "VIOLETA", "NARANJA", "INDETERMINADO", "OTRO",
    ))


class ParticulaSerializer(serializers.ModelSerializer):
    id_casilla = serializers.IntegerField(source="fk_casilla_id", read_only=True, allow_null=True)
    area_um2 = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )
    perimetro_um = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )

    class Meta:
        model = Particula
        fields = (
            "id_particula",
            "id_casilla",
            "area_um2",
            "perimetro_um",
            "circularidad",
            "convexidad",
            "clase_n1",
            "confianza_n1",
            "clase_n2",
            "confianza_n2",
            "clase_n3",
            "color_automatico",
            "fecha_revision_color",
            "confianza_n3",
            "clase_n4",
            "confianza_n4",
            "bbox_xyxy",
            "segmentacion_xy",
            "color_rgb",
            "fuente_color",
            "escala_um_por_pixel",
            "calibracion_verificada",
        )
        read_only_fields = fields


class CasillaSerializer(serializers.ModelSerializer):
    cantidad_particulas = serializers.IntegerField(source="particulas.count", read_only=True)

    class Meta:
        model = Casilla
        fields = (
            "id_casilla", "etiqueta", "bbox_xyxy", "confianza", "cantidad_particulas",
        )
        read_only_fields = fields


class MediaImagenPublicSerializer(serializers.ModelSerializer):
    """Metadatos públicos al propietario; nunca revelar la ruta privada."""

    class Meta:
        model = MediaImagen
        fields = ("id_media", "tipo", "nombre_original", "fecha_registro")
        read_only_fields = fields


class ResumenAnalisisSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    fibra = serializers.IntegerField()
    fragmento = serializers.IntegerField()
    confianza_media = serializers.FloatField()


class AnalisisSerializer(serializers.ModelSerializer):
    muestra = MuestraResumenSerializer(source="fk_muestra", read_only=True)
    id_dataset = serializers.IntegerField(source="fk_dataset_id", read_only=True, allow_null=True)
    total_particulas = serializers.IntegerField(source="particulas.count", read_only=True)
    particulas = ParticulaSerializer(many=True, read_only=True)
    casillas = CasillaSerializer(many=True, read_only=True)
    archivos_media = MediaImagenPublicSerializer(many=True, read_only=True)
    resumen = serializers.SerializerMethodField()
    nombre_archivo_original = serializers.SerializerMethodField()
    ruta_imagen_original = serializers.SerializerMethodField()
    ruta_imagen_segmentada = serializers.SerializerMethodField()

    class Meta:
        model = Analisis
        fields = (
            "id_analisis",
            "id_dataset",
            "muestra",
            "modelo_version",
            "modelo_casillas_version",
            "estado_casillas",
            "id_tarea",
            "error_procesamiento",
            "fecha_inicio_procesamiento",
            "fecha_fin_procesamiento",
            "fecha_analisis",
            "nombre_archivo_original",
            "archivos_media",
            "ruta_imagen_original",
            "ruta_imagen_segmentada",
            "canal_led",
            "tiempo_procesamiento_s",
            "estado",
            "total_particulas",
            "resumen",
            "particulas",
            "casillas",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_blank=True))
    def get_nombre_archivo_original(self, obj):
        # Mantener la clave histórica del API para los clientes existentes.
        # Una nueva carga obtiene el dato de MEDIA, no del nombre UUID en disco.
        original = next(
            (media for media in obj.archivos_media.all() if media.tipo == "ORIGINAL"),
            None,
        )
        return (original.nombre_original if original and original.nombre_original
                else obj.nombre_archivo_original)

    def _file_url(self, obj, archivo, tipo):
        if not archivo or not archivo.name:
            return None
        from django.urls import reverse

        url = reverse("analisis-private-media", args=[obj.pk, tipo])
        request = self.context.get("request")
        return request.build_absolute_uri(url) if request else url

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_ruta_imagen_original(self, obj):
        return self._file_url(obj, obj.ruta_imagen_original, "original")

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_ruta_imagen_segmentada(self, obj):
        return self._file_url(obj, obj.ruta_imagen_segmentada, "anotada")

    @extend_schema_field(ResumenAnalisisSerializer)
    def get_resumen(self, obj):
        particulas = list(obj.particulas.all())
        total = len(particulas)
        return {
            "total": total,
            "fibra": sum(p.clase_n4 == "FIBRA" for p in particulas),
            "fragmento": sum(p.clase_n4 == "FRAGMENTO" for p in particulas),
            "confianza_media": round(
                sum(float(p.confianza_n4) for p in particulas) / total, 4
            )
            if total
            else 0.0,
        }

    def to_representation(self, instance):
        """Muestra asociaciones vigentes, incluso en análisis anteriores al 50 %.

        No se modifica el FK persistido: la revisión es solo de lectura y la
        cantidad bruta de partículas conserva la salida íntegra de YOLO.
        """
        resultado = super().to_representation(instance)
        particulas = list(instance.particulas.all())
        casillas = list(instance.casillas.all())
        asignaciones, conteos = asociaciones_casillas_vigentes(particulas, casillas)
        for fila in resultado["particulas"]:
            fila["id_casilla"] = asignaciones.get(fila["id_particula"])
        for fila in resultado["casillas"]:
            fila["cantidad_particulas"] = conteos[fila["id_casilla"]]
        return resultado


class DatasetAnalisisReporteSerializer(serializers.Serializer):
    dataset = DatasetAnalisisDetalleSerializer()
    details = AnalisisSerializer(many=True)


class AnalisisCreateSerializer(serializers.ModelSerializer):
    muestra = serializers.PrimaryKeyRelatedField(
        queryset=Muestra.objects.all(), source="fk_muestra", required=False
    )
    muestra_id = serializers.PrimaryKeyRelatedField(
        queryset=Muestra.objects.all(), source="fk_muestra", required=False,
        write_only=True,
    )
    dataset_id = serializers.PrimaryKeyRelatedField(
        queryset=Dataset.objects.filter(fk_muestra__isnull=False),
        source="fk_dataset", required=False, write_only=True,
    )
    imagen = serializers.FileField(write_only=True, source="ruta_imagen_original")
    canal_led = serializers.CharField(max_length=20, default="BLANCO")

    class Meta:
        model = Analisis
        fields = ("muestra", "muestra_id", "dataset_id", "canal_led", "imagen")

    def _validar_propietario(self, muestra):
        request = self.context.get("request")
        if request and muestra.fk_usuario_id != request.user.id_usuario:
            raise serializers.ValidationError(
                "La muestra no pertenece al usuario autenticado."
            )
        return muestra

    def validate_muestra(self, muestra):
        return self._validar_propietario(muestra)

    def validate_muestra_id(self, muestra):
        return self._validar_propietario(muestra)

    def validate(self, attrs):
        if "fk_muestra" not in attrs:
            raise serializers.ValidationError(
                {"muestra": "Debe indicar la muestra que se analizará."}
            )
        if self.initial_data.get("muestra") and self.initial_data.get("muestra_id"):
            raise serializers.ValidationError(
                {"muestra": "Use solo uno de los campos muestra o muestra_id."}
            )
        dataset = attrs.get("fk_dataset")
        muestra = attrs.get("fk_muestra")
        if dataset and (
            dataset.fk_muestra_id != muestra.pk
            or dataset.fk_usuario_id != self.context["request"].user.pk
        ):
            raise serializers.ValidationError(
                {"dataset_id": "El dataset no pertenece a esta muestra o usuario."}
            )
        return attrs

    def validate_imagen(self, imagen):
        tipos_permitidos = {"image/jpeg", "image/png", "image/webp"}
        extensiones_permitidas = {".jpg", ".jpeg", ".png", ".webp"}
        nombre = imagen.name.lower()
        if not any(nombre.endswith(extension) for extension in extensiones_permitidas):
            raise serializers.ValidationError("Formato no permitido. Use JPEG, PNG o WebP.")
        content_type = getattr(imagen, "content_type", None)
        if content_type and content_type not in tipos_permitidos:
            raise serializers.ValidationError("Formato no permitido. Use JPEG, PNG o WebP.")
        if imagen.size > 10 * 1024 * 1024:
            raise serializers.ValidationError("La imagen no puede superar los 10 MB.")
        try:
            posicion = imagen.tell()
            with Image.open(imagen) as imagen_pillow:
                imagen_pillow.verify()
            imagen.seek(posicion)
        except (UnidentifiedImageError, OSError) as exc:
            raise serializers.ValidationError("El archivo no contiene una imagen válida.") from exc
        except ModuleNotFoundError as exc:
            # Ultralytics sustituye PIL.Image.open y, ante archivos inválidos,
            # intenta registrar opcionalmente HEIF mediante pi_heif. Una imagen
            # inválida de tipo PNG/JPEG/WebP debe recibir HTTP 400 aunque ese
            # complemento no esté instalado en la imagen Linux de producción.
            if exc.name != "pi_heif":
                raise
            raise serializers.ValidationError("El archivo no contiene una imagen válida.") from exc
        return imagen


class ReporteAnalisisMetadataSerializer(serializers.Serializer):
    id_analisis = serializers.IntegerField()
    muestra = serializers.CharField()
    punto_monitoreo = serializers.CharField()
    fecha_colecta = serializers.DateField()
    fecha_analisis = serializers.DateTimeField()
    modelo_version = serializers.CharField()
    canal_led = serializers.CharField()
    estado = serializers.CharField()
    tiempo_procesamiento_s = serializers.FloatField(allow_null=True)


class ReporteResumenSerializer(serializers.Serializer):
    total_particulas = serializers.IntegerField()
    area_total_um2 = serializers.FloatField(allow_null=True)
    area_promedio_um2 = serializers.FloatField(allow_null=True)
    area_maxima_um2 = serializers.FloatField(allow_null=True)
    perimetro_promedio_um = serializers.FloatField(allow_null=True)
    circularidad_promedio = serializers.FloatField(allow_null=True)
    convexidad_promedio = serializers.FloatField(allow_null=True)


class DistribucionClaseSerializer(serializers.Serializer):
    clase = serializers.CharField()
    total = serializers.IntegerField()


class ReporteDistribucionSerializer(serializers.Serializer):
    n1 = DistribucionClaseSerializer(many=True)
    n2 = DistribucionClaseSerializer(many=True)
    n3 = DistribucionClaseSerializer(many=True)
    n4 = DistribucionClaseSerializer(many=True)


class AnalisisReporteSerializer(serializers.Serializer):
    analisis = ReporteAnalisisMetadataSerializer()
    resumen = ReporteResumenSerializer()
    distribucion = ReporteDistribucionSerializer()


class UsuarioAdminCreateSerializer(serializers.Serializer):
    nombre_completo = serializers.CharField(max_length=160)
    username = serializers.CharField(max_length=50)
    email = serializers.EmailField(max_length=120)
    password = serializers.CharField(min_length=8, max_length=128, write_only=True)
    rol = serializers.ChoiceField(choices=("INVESTIGADOR", "ADMINISTRADOR", "INVITADO"), default="INVESTIGADOR")
    activo = serializers.BooleanField(default=True)

    def validate(self, attrs):
        desconocidos = set(self.initial_data) - set(self.fields)
        if desconocidos:
            raise serializers.ValidationError({
                "campos": f"No se permiten campos adicionales: {', '.join(sorted(desconocidos))}."
            })
        nombre = " ".join(attrs["nombre_completo"].split())
        if len(nombre) < 2:
            raise serializers.ValidationError({"nombre_completo": "Ingrese el nombre completo."})
        attrs["nombre_completo"] = nombre
        if Usuario.objects.filter(username__iexact=attrs["username"]).exists():
            raise serializers.ValidationError({"username": "Este nombre de usuario ya existe."})
        if Usuario.objects.filter(email__iexact=attrs["email"]).exists():
            raise serializers.ValidationError({"email": "Este correo ya está registrado."})
        validate_password(attrs["password"])
        return attrs

    def create(self, validated_data):
        nombre = validated_data["nombre_completo"]
        nombres, separador, apellidos = nombre.partition(" ")
        rol = Rol.objects.get_or_create(nombre=validated_data["rol"])[0]
        return Usuario.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"].lower(),
            password=validated_data["password"],
            nombres=nombres,
            apellidos=apellidos if separador else "",
            fk_rol=rol,
            activo=validated_data["activo"],
        )


class UsuarioAdminUpdateSerializer(serializers.Serializer):
    nombre_completo = serializers.CharField(max_length=160)
    rol = serializers.ChoiceField(choices=("INVESTIGADOR", "ADMINISTRADOR", "INVITADO"))
    activo = serializers.BooleanField()

    def validate(self, attrs):
        desconocidos = set(self.initial_data) - set(self.fields)
        if desconocidos:
            raise serializers.ValidationError({
                "campos": f"No se permiten campos adicionales: {', '.join(sorted(desconocidos))}."
            })
        return attrs

    def update(self, instance, validated_data):
        nombre = " ".join(validated_data["nombre_completo"].split())
        nombres, separador, apellidos = nombre.partition(" ")
        instance.nombres = nombres
        instance.apellidos = apellidos if separador else ""
        instance.fk_rol = Rol.objects.get_or_create(nombre=validated_data["rol"])[0]
        instance.activo = validated_data["activo"]
        instance.save(update_fields=["nombres", "apellidos", "fk_rol", "activo"])
        return instance


class DatasetSerializer(serializers.ModelSerializer):
    archivo = serializers.FileField(write_only=True)
    archivo_url = serializers.SerializerMethodField()

    class Meta:
        model = Dataset
        fields = (
            "id_dataset", "nombre", "version", "descripcion", "archivo",
            "archivo_url", "total_imagenes", "fecha_creacion",
        )
        read_only_fields = ("id_dataset", "total_imagenes", "fecha_creacion", "archivo_url")

    def validate_archivo(self, archivo):
        try:
            self.context["total_imagenes"] = inspeccionar_dataset(archivo)
        except DatasetInvalidoError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return archivo

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_archivo_url(self, obj):
        if not obj.archivo:
            return None
        from django.urls import reverse

        request = self.context.get("request")
        url = reverse("dataset-private-media", args=[obj.pk])
        return request.build_absolute_uri(url) if request else url


class EntrenamientoSerializer(serializers.ModelSerializer):
    nombre = serializers.SerializerMethodField()
    dataset = serializers.IntegerField(source="fk_dataset_id", read_only=True, allow_null=True)
    dataset_nombre = serializers.CharField(source="fk_dataset.nombre", read_only=True, allow_null=True)
    dataset_version = serializers.CharField(source="fk_dataset.version", read_only=True, allow_null=True)
    dataset_imagenes = serializers.IntegerField(source="fk_dataset.total_imagenes", read_only=True, allow_null=True)
    modelo_url = serializers.SerializerMethodField()

    class Meta:
        model = Entrenamiento
        fields = (
            "id_entrenamiento", "nombre", "dataset", "dataset_nombre", "dataset_version",
            "dataset_imagenes", "version", "origen", "estado", "epocas_totales",
            "epoca_actual", "metricas", "modelo_url", "error", "activo",
            "fecha_inicio", "fecha_fin",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.CharField)
    def get_nombre(self, obj):
        return obj.nombre or f"Modelo {obj.version}"

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_modelo_url(self, obj):
        if not obj.ruta_modelo:
            return None
        from django.urls import reverse

        request = self.context.get("request")
        url = reverse("entrenamiento-private-media", args=[obj.pk])
        return request.build_absolute_uri(url) if request else url


class EntrenamientoCreateSerializer(serializers.Serializer):
    dataset_id = serializers.PrimaryKeyRelatedField(
        queryset=Dataset.objects.filter(fk_muestra__isnull=True), source="fk_dataset"
    )
    epocas = serializers.IntegerField(min_value=1, max_value=300, default=50)

    def validate_dataset_id(self, dataset):
        if not dataset.archivo:
            raise serializers.ValidationError("El dataset no tiene un archivo ZIP asociado.")
        return dataset


class ModeloImportarSerializer(serializers.Serializer):
    nombre = serializers.CharField(max_length=80, required=False, trim_whitespace=True)
    version = serializers.CharField(max_length=30)
    archivo = serializers.FileField()

    def validate_version(self, version):
        version = version.strip()
        if not version or any(not (car.isalnum() or car in "-_.") for car in version):
            raise serializers.ValidationError("Usa una versión con letras, números, guiones o puntos.")
        if Entrenamiento.objects.filter(version__iexact=version).exists():
            raise serializers.ValidationError("Ya existe un modelo con esa versión.")
        from .services.modelos import configuracion_actual, version_predeterminada

        if version.casefold() == version_predeterminada(configuracion_actual()).casefold():
            raise serializers.ValidationError("Esa versión ya pertenece al modelo predeterminado.")
        return version

    def validate_nombre(self, nombre):
        if not nombre:
            raise serializers.ValidationError("El nombre del modelo es obligatorio.")
        return nombre

    def validate_archivo(self, archivo):
        from .services.entrenamiento import validar_checkpoint
        try:
            validar_checkpoint(archivo)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return archivo


class ModeloCatalogoSerializer(serializers.Serializer):
    id = serializers.CharField()
    nombre = serializers.CharField()
    version = serializers.CharField()
    origen = serializers.CharField()
    activo = serializers.BooleanField()
    disponible = serializers.BooleanField()
    archivo = serializers.CharField()
    id_entrenamiento = serializers.IntegerField(allow_null=True)
    dataset = serializers.IntegerField(allow_null=True)
    estado = serializers.CharField()
    fecha_creacion = serializers.DateTimeField(allow_null=True)


class ModeloMetadatosActualizarSerializer(serializers.Serializer):
    nombre = serializers.CharField(max_length=80, required=False, trim_whitespace=True)
    version = serializers.CharField(max_length=30, required=False, trim_whitespace=True)

    def validate_nombre(self, valor):
        if not valor.strip():
            raise serializers.ValidationError("El nombre no puede estar vacío.")
        return valor

    def validate_version(self, valor):
        if not valor or any(not (car.isalnum() or car in "-_.") for car in valor):
            raise serializers.ValidationError("Usa una versión con letras, números, guiones o puntos.")
        return valor

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Indica al menos nombre o versión.")
        return attrs
