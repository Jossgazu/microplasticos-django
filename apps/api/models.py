import unicodedata
from pathlib import Path
from uuid import uuid4

from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


# ---------- Managers ----------
class UsuarioManager(BaseUserManager):
    def _resolver_rol(self, valor):
        if isinstance(valor, Rol):
            return valor
        if valor is None:
            return Rol.objects.get_or_create(nombre="INVESTIGADOR")[0]
        if isinstance(valor, int):
            return Rol.objects.get(pk=valor)
        if isinstance(valor, str):
            valor = valor.strip()
            if valor.isdigit():
                return Rol.objects.get(pk=int(valor))
            return Rol.objects.get_or_create(nombre=valor.upper())[0]
        raise TypeError("fk_rol debe ser una instancia de Rol, un ID o un nombre.")

    def create_user(self, username, email, password=None, **extra_fields):
        if not username:
            raise ValueError('El username es obligatorio')
        if not email:
            raise ValueError('El email es obligatorio')
        rol = extra_fields.pop("fk_rol", None)
        if rol is None:
            rol = extra_fields.pop("fk_rol_id", None)
        extra_fields["fk_rol"] = self._resolver_rol(rol)
        email = self.normalize_email(email)
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)   # hashea aquí (AbstractBaseUser)
        user.save(using=self._db)
        return user

    def create_superuser(self, username, email, password=None, **extra_fields):
        extra_fields.setdefault('activo', True)
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields['fk_rol'] = Rol.objects.get_or_create(
            nombre="ADMINISTRADOR",
            defaults={"descripcion": "Administra usuarios, datasets y modelos."},
        )[0]
        if extra_fields["is_staff"] is not True:
            raise ValueError("El superusuario debe tener is_staff=True.")
        if extra_fields["is_superuser"] is not True:
            raise ValueError("El superusuario debe tener is_superuser=True.")
        return self.create_user(username, email, password, **extra_fields)


# ---------- 1. ROL ----------
class Rol(models.Model):
    id_rol = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=30, unique=True)
    descripcion = models.CharField(max_length=150, null=True, blank=True)

    class Meta:
        db_table = 'ROL'

    def __str__(self):
        return self.nombre


# ---------- 2. USUARIO ----------
class Usuario(AbstractBaseUser, PermissionsMixin):
    # AbstractBaseUser ya trae: set_password(), check_password() y last_login.
    # Con db_column mapeamos los nombres exactos del diccionario de datos.

    id_usuario = models.AutoField(primary_key=True)
    fk_rol = models.ForeignKey(Rol, on_delete=models.PROTECT, db_column='id_rol',
                               related_name='usuarios')
    username = models.CharField(max_length=50, unique=True)          # AbstractBaseUser NO lo trae
    email = models.EmailField(max_length=120, unique=True)
    password = models.CharField(db_column='password_hash', max_length=128)  # heredado, renombrado
    nombres = models.CharField(max_length=80)
    apellidos = models.CharField(max_length=80)
    activo = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    fecha_registro = models.DateTimeField(auto_now_add=True)
    last_login = models.DateTimeField(db_column='ultimo_acceso', null=True, blank=True)

    objects = UsuarioManager()

    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = ['email', 'nombres', 'apellidos']

    class Meta:
        db_table = 'USUARIO'

    @property
    def is_active(self):
        return self.activo

    def __str__(self):
        return f"{self.nombres} {self.apellidos} ({self.username})"


# ---------- 3. DATASETM ----------
class Dataset(models.Model):
    id_dataset = models.AutoField(primary_key=True)
    fk_usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT, db_column='id_usuario',
                                   related_name='datasets')
    # Cada fila de DATASETM representa un lote de carga de una MUESTRA.
    # Nullable para conservar datasets legacy de entrenamiento sin muestra.
    fk_muestra = models.ForeignKey(
        'Muestra', on_delete=models.PROTECT, db_column='id_muestra',
        related_name='lotes_analisis', null=True, blank=True,
    )
    nombre = models.CharField(max_length=80)
    version = models.CharField(max_length=20)
    descripcion = models.CharField(max_length=300, null=True, blank=True)
    archivo = models.FileField(upload_to='datasets/archivos/', max_length=260, null=True, blank=True)
    total_imagenes = models.PositiveIntegerField(default=0)
    fecha_creacion = models.DateTimeField(auto_now_add=True)   # auto_now_add, NO auto_now

    class Meta:
        db_table = 'DATASETM'
        unique_together = ('nombre', 'version')   # "UNIQUE con nombre"

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Entrenamiento(models.Model):
    ESTADOS = [('EN_COLA', 'En cola'), ('ENTRENANDO', 'Entrenando'),
               ('COMPLETADO', 'Completado'), ('ERROR', 'Error')]
    ORIGENES = [('ENTRENADO', 'Entrenado en la plataforma'), ('IMPORTADO', 'Archivo importado')]

    id_entrenamiento = models.AutoField(primary_key=True)
    fk_dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT, db_column='id_dataset',
                                   related_name='entrenamientos', null=True, blank=True)
    fk_usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT, db_column='id_usuario',
                                   related_name='entrenamientos')
    # Un checkpoint importado ya está entrenado: este registro solo lo cataloga.
    nombre = models.CharField(max_length=80, blank=True, default='')
    version = models.CharField(max_length=30)
    estado = models.CharField(max_length=15, choices=ESTADOS, default='EN_COLA')
    origen = models.CharField(max_length=12, choices=ORIGENES, default='ENTRENADO')
    epocas_totales = models.PositiveIntegerField(default=0)
    epoca_actual = models.PositiveIntegerField(default=0)
    metricas = models.JSONField(default=dict, blank=True)
    ruta_modelo = models.FileField(upload_to='modelos/entrenados/', max_length=260, null=True, blank=True)
    error = models.TextField(blank=True)
    activo = models.BooleanField(default=False)
    fecha_inicio = models.DateTimeField(auto_now_add=True)
    fecha_fin = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'ENTRENAMIENTO'
        ordering = ('-fecha_inicio',)

    def __str__(self):
        return f"{self.version} ({self.estado})"


class ConfiguracionModelos(models.Model):
    """Singleton persistente para el modelo del sistema y su selección global.

    El archivo del predeterminado sigue siendo el de settings.MODEL_PATH. Solo
    sus metadatos y la selección se guardan en PostgreSQL.
    """

    id_configuracion = models.PositiveSmallIntegerField(primary_key=True, default=1)
    nombre_predeterminado = models.CharField(max_length=80, blank=True, default='')
    version_predeterminada = models.CharField(max_length=30, blank=True, default='')
    predeterminado_activo = models.BooleanField(default=True)
    revision = models.UUIDField(default=uuid4, editable=False)

    class Meta:
        db_table = 'CONFIGURACION_MODELOS'

    def __str__(self):
        return 'Configuración del catálogo YOLO'


# ---------- 4. IMAGEN ----------
def ruta_imagen(instance, filename):
    # guarda en: MEDIA_ROOT/datasets/<id_dataset>/<archivo>
    return f"datasets/{instance.fk_dataset_id}/{filename}"


class Imagen(models.Model):
    N1 = [('PLASTICO', 'Plástico'), ('MINERAL', 'Mineral')]
    N4 = [('FIBRA', 'Fibra'), ('FRAGMENTO', 'Fragmento'), ('ESFERA', 'Esfera'), ('IRREGULAR', 'Irregular')]
    FUENTE = [('LABORATORIO', 'Laboratorio'),
              ('DATASET_SECUNDARIO', 'Dataset secundario'),
              ('SINTETICA', 'Sintética')]

    id_imagen = models.AutoField(primary_key=True)
    fk_dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT, db_column='id_dataset',
                                   related_name='imagenes')
    ruta_archivo = models.FileField(upload_to=ruta_imagen, max_length=260)
    hash_sha256 = models.CharField(max_length=64, unique=True)
    etiqueta_n1 = models.CharField(max_length=20, choices=N1)
    etiqueta_n2 = models.CharField(max_length=20, null=True, blank=True)   # polímero; NULL si mineral
    etiqueta_n3 = models.CharField(max_length=20)                          # color dominante
    etiqueta_n4 = models.CharField(max_length=20, choices=N4)
    fuente = models.CharField(max_length=20, choices=FUENTE)
    fecha_carga = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'IMAGEN'

    def __str__(self):
        return self.ruta_archivo.name


# ---------- 5. MUESTRA ----------
class Muestra(models.Model):
    id_muestra = models.AutoField(primary_key=True)
    fk_usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT, db_column='id_usuario',
                                   related_name='muestras')
    codigo = models.CharField(max_length=20, unique=True)
    punto_monitoreo = models.CharField(max_length=120)
    latitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                  validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                   validators=[MinValueValidator(-180), MaxValueValidator(180)])
    fecha_colecta = models.DateField()                        # DATE, no DATETIME
    observaciones = models.CharField(max_length=300, null=True, blank=True)
    fecha_registro = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'MUESTRA'

    def __str__(self):
        return self.codigo


# ---------- 6. ANALISIS ----------
def ruta_analisis_original(instance, filename):
    """Nombre no predecible para cada nueva imagen, manteniendo su extensión."""
    extension = Path(filename).suffix.lower()
    if extension not in {".jpg", ".jpeg", ".png", ".webp"}:
        extension = ".bin"
    return f"analisis/originales/{uuid4().hex}{extension}"


def ruta_analisis_anotada(instance, filename):
    """La salida YOLO se guarda como JPEG con UUID independiente."""
    return f"analisis/segmentadas/{uuid4().hex}.jpg"


class Analisis(models.Model):
    ESTADOS = [('EN_COLA', 'En cola'), ('EN_PROCESO', 'En proceso'),
               ('COMPLETADO', 'Completado'), ('ERROR', 'Error')]

    id_analisis = models.AutoField(primary_key=True)
    fk_muestra = models.ForeignKey(Muestra, on_delete=models.PROTECT, db_column='id_muestra',
                                   related_name='analisis')
    # Nullable mientras los clientes y procesos anteriores siguen creando
    # ANALISIS vinculados únicamente a MUESTRA.
    fk_dataset = models.ForeignKey(
        Dataset, on_delete=models.PROTECT, db_column='id_dataset',
        related_name='analisis', null=True, blank=True,
    )
    fk_usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT, db_column='id_usuario',
                                   related_name='analisis')
    # Entrenamiento.version admite 30 caracteres y también se almacena aquí.
    # Si este campo queda en 20, PostgreSQL falla al guardar un análisis
    # procesado con un modelo importado cuya versión tenga 21-30 caracteres.
    modelo_version = models.CharField(max_length=30)
    id_tarea = models.CharField(max_length=64, null=True, blank=True)   # id de la tarea Celery
    error_procesamiento = models.TextField(blank=True, default='')
    fecha_inicio_procesamiento = models.DateTimeField(null=True, blank=True)
    fecha_fin_procesamiento = models.DateTimeField(null=True, blank=True)
    fecha_analisis = models.DateTimeField(auto_now_add=True)
    ruta_imagen_original = models.FileField(upload_to=ruta_analisis_original, max_length=260)
    # Nombre recibido en la subida antes de reemplazarlo por UUID en media.
    # Permite recuperar identificadores de laboratorio (p.ej. "LC C4.jpg")
    # para el CSV; los análisis históricos no tienen ese dato y quedan vacíos.
    nombre_archivo_original = models.CharField(max_length=255, blank=True, default='')
    ruta_imagen_segmentada = models.FileField(upload_to=ruta_analisis_anotada,
                                              max_length=260, null=True, blank=True)
    canal_led = models.CharField(max_length=20)
    tiempo_procesamiento_s = models.DecimalField(max_digits=6, decimal_places=2,
                                                 null=True, blank=True,
                                                 validators=[MinValueValidator(0)])
    estado = models.CharField(max_length=15, choices=ESTADOS, default='EN_COLA')
    # El detector auxiliar es independiente del modelo activo de microplásticos.
    ESTADOS_CASILLAS = [
        ('NO_CONFIGURADO', 'Sin modelo auxiliar'),
        ('COMPLETADO', 'Casillas detectadas'),
        ('SIN_DETECCIONES', 'Sin casillas detectadas'),
        ('ERROR', 'Error del modelo auxiliar'),
    ]
    estado_casillas = models.CharField(
        max_length=20, choices=ESTADOS_CASILLAS, default='NO_CONFIGURADO',
    )
    modelo_casillas_version = models.CharField(max_length=30, blank=True, default='')

    class Meta:
        db_table = 'ANALISIS'

    def __str__(self):
        return f"Análisis #{self.id_analisis} – {self.fk_muestra.codigo}"


def nombre_original_seguro(nombre):
    """Conserva el nombre de laboratorio sin directorios ni caracteres de control.

    Los separadores Windows y POSIX se eliminan, sin derivar el nombre del UUID
    asignado al archivo persistido en el almacenamiento privado.
    """
    limpio = unicodedata.normalize('NFC', str(nombre or ''))
    limpio = limpio.replace('\\', '/').rsplit('/', 1)[-1]
    limpio = ''.join(caracter for caracter in limpio if unicodedata.category(caracter) != 'Cc')
    limpio = limpio.strip()
    return ('' if limpio in {'.', '..'} else limpio)[:255]


class MediaImagen(models.Model):
    """Metadatos del archivo: la imagen sigue alojada una sola vez en ANALISIS.

    No hay FileField adicional: ruta_archivo apunta al nombre privado existente
    y las URLs continúan resolviéndose mediante el propietario de ANALISIS.
    """

    TIPOS = [('ORIGINAL', 'Original'), ('ANOTADA', 'Anotada')]

    id_media = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    fk_analisis = models.ForeignKey(
        Analisis, on_delete=models.CASCADE, db_column='id_analisis',
        related_name='archivos_media',
    )
    tipo = models.CharField(max_length=8, choices=TIPOS)
    nombre_original = models.CharField(max_length=255, blank=True, default='')
    ruta_archivo = models.CharField(max_length=260)
    fecha_registro = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'MEDIA'
        constraints = [
            models.UniqueConstraint(
                fields=('fk_analisis', 'tipo'), name='media_tipo_por_analisis',
            ),
        ]

    @classmethod
    def registrar(cls, analisis, tipo):
        """Crea o actualiza metadatos cuando el FileField real ya fue guardado.

        Idempotente ante reintentos Celery: mantiene el UUID y fecha originales.
        """
        if tipo == 'ORIGINAL':
            ruta = analisis.ruta_imagen_original.name
            nombre = nombre_original_seguro(analisis.nombre_archivo_original)
        elif tipo == 'ANOTADA':
            ruta = analisis.ruta_imagen_segmentada.name
            nombre = ''  # El JPEG generado no tiene nombre de captura externo.
        else:
            raise ValueError(f'Tipo de archivo MEDIA desconocido: {tipo}')
        if not ruta:
            return None
        media, _ = cls.objects.update_or_create(
            fk_analisis=analisis,
            tipo=tipo,
            defaults={'nombre_original': nombre, 'ruta_archivo': ruta},
        )
        return media


# ---------- 7. CASILLA Y PARTICULA ----------
class Casilla(models.Model):
    """Región identificada por el detector auxiliar en una imagen analizada."""

    id_casilla = models.AutoField(primary_key=True)
    fk_analisis = models.ForeignKey(
        Analisis, on_delete=models.CASCADE, db_column='id_analisis',
        related_name='casillas',
    )
    indice = models.PositiveIntegerField()
    etiqueta = models.CharField(max_length=80)
    bbox_xyxy = models.JSONField()
    confianza = models.DecimalField(
        max_digits=5, decimal_places=4,
        validators=[MinValueValidator(0), MaxValueValidator(1)],
    )

    class Meta:
        db_table = 'CASILLA'
        ordering = ('indice',)
        constraints = [
            models.UniqueConstraint(
                fields=('fk_analisis', 'indice'), name='casilla_indice_por_analisis',
            ),
        ]

    def __str__(self):
        return f"{self.etiqueta} (análisis #{self.fk_analisis_id})"


class Particula(models.Model):
    id_particula = models.AutoField(primary_key=True)
    fk_analisis = models.ForeignKey(Analisis, on_delete=models.PROTECT, db_column='id_analisis',
                                    related_name='particulas')
    fk_casilla = models.ForeignKey(
        Casilla, on_delete=models.SET_NULL, db_column='id_casilla',
        related_name='particulas', null=True, blank=True,
    )
    area_um2 = models.DecimalField(max_digits=12, decimal_places=2,
                                   validators=[MinValueValidator(0.01)])
    perimetro_um = models.DecimalField(max_digits=12, decimal_places=2,
                                       validators=[MinValueValidator(0.01)])
    circularidad = models.DecimalField(max_digits=5, decimal_places=4,
                                       validators=[MinValueValidator(0), MaxValueValidator(1)])
    convexidad = models.DecimalField(max_digits=5, decimal_places=4,
                                     validators=[MinValueValidator(0), MaxValueValidator(1)])
    clase_n1 = models.CharField(max_length=20)
    confianza_n1 = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True,
                                       validators=[MinValueValidator(0), MaxValueValidator(1)])
    clase_n2 = models.CharField(max_length=20, null=True, blank=True)      # NULL si es mineral
    confianza_n2 = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True,
                                       validators=[MinValueValidator(0), MaxValueValidator(1)])
    clase_n3 = models.CharField(max_length=20)
    # Conservar el resultado original al registrar una revisión visual.
    color_automatico = models.CharField(max_length=20, null=True, blank=True)
    fecha_revision_color = models.DateTimeField(null=True, blank=True)
    confianza_n3 = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True,
                                      validators=[MinValueValidator(0), MaxValueValidator(1)])
    clase_n4 = models.CharField(max_length=20)
    confianza_n4 = models.DecimalField(max_digits=5, decimal_places=4,
                                       validators=[MinValueValidator(0), MaxValueValidator(1)])
    bbox_xyxy = models.JSONField(null=True, blank=True)
    # Vértices [x, y] en píxeles de la imagen original; NULL para modelos detect.
    segmentacion_xy = models.JSONField(null=True, blank=True)
    # Media RGB [R, G, B] de los píxeles en la máscara (o de la caja en detect).
    color_rgb = models.JSONField(null=True, blank=True)
    fuente_color = models.CharField(
        max_length=10, choices=[('MASCARA', 'Máscara'), ('CAJA', 'Caja')], default='CAJA'
    )
    # Calibración usada durante la inferencia, incluso si el área es de máscara.
    escala_um_por_pixel = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    # Históricos: escala almacenada no equivale a calibración certificada.
    calibracion_verificada = models.BooleanField(default=False)

    class Meta:
        db_table = 'PARTICULA'

    def __str__(self):
        return f"Partícula #{self.id_particula}"
