"""
Modelos Django alineados con el Diccionario de Datos (Cuadros 50-56)
y el diagrama ER. Motor: SQL Server 2022 (mssql-django).

Notas:
- CheckConstraint usa `condition=` (Django >= 5.1). En Django 4.2 / 5.0
  reemplaza `condition=` por `check=`.
- En settings.py: AUTH_USER_MODEL = '<tu_app>.Usuario'
"""
from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
VALIDADORES_0_1 = [MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('1'))]


def ruta_imagen_dataset(instance, filename):
    """upload_to de IMAGEN.ruta_archivo (volumen de medios)."""
    return f'datasets/{instance.fk_dataset_id}/{filename}'


def ruta_imagen_original(instance, filename):
    return f'analisis/originales/{filename}'


def ruta_imagen_segmentada(instance, filename):
    return f'analisis/segmentadas/{filename}'


# ---------------------------------------------------------------------------
# ROL 
# ---------------------------------------------------------------------------
class Rol(models.Model):
    class Nombre(models.TextChoices):
        ADMINISTRADOR = 'ADMINISTRADOR', 'Administrador'
        INVESTIGADOR = 'INVESTIGADOR', 'Investigador'
        INVITADO = 'INVITADO', 'Invitado'

    id_rol = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=30, unique=True, choices=Nombre.choices)
    descripcion = models.CharField(max_length=150, null=True, blank=True)

    class Meta:
        db_table = 'ROL'

    def __str__(self):
        return self.nombre


# ---------------------------------------------------------------------------
# USUARIO  
# ---------------------------------------------------------------------------
class UsuarioManager(BaseUserManager):
    def create_user(self, username, email, password=None, **extra_fields):
        if not username:
            raise ValueError('El username es obligatorio.')
        if not email:
            raise ValueError('El email es obligatorio.')
        user = self.model(
            username=username,
            email=self.normalize_email(email),
            **extra_fields,
        )
        user.set_password(password)  
        user.save(using=self._db)
        return user

    def create_superuser(self, username, email, password=None, **extra_fields):
        rol, _ = Rol.objects.get_or_create(
            nombre=Rol.Nombre.ADMINISTRADOR,
            defaults={'descripcion': 'Acceso total al sistema.'},
        )
        extra_fields.setdefault('fk_rol', rol)
        return self.create_user(username, email, password, **extra_fields)


class Usuario(AbstractBaseUser):
    id_usuario = models.AutoField(primary_key=True)
    fk_rol = models.ForeignKey(
        Rol, on_delete=models.PROTECT, related_name='usuarios',
        db_column='id_rol',
    )
    username = models.CharField(max_length=50, unique=True)
    email = models.EmailField(max_length=120, unique=True)

    password = models.CharField(max_length=128, db_column='password_hash')
    last_login = models.DateTimeField(
        null=True, blank=True, db_column='ultimo_acceso',
    )

    nombres = models.CharField(max_length=80)
    apellidos = models.CharField(max_length=80)
    activo = models.BooleanField(default=True)
    fecha_registro = models.DateTimeField(auto_now_add=True)

    objects = UsuarioManager()

    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = ['email', 'nombres', 'apellidos']

    class Meta:
        db_table = 'USUARIO'

    def __str__(self):
        return self.username

    @property
    def is_active(self):
        return self.activo

    @property
    def is_staff(self):
        return self.activo and self.fk_rol.nombre == Rol.Nombre.ADMINISTRADOR

    def has_perm(self, perm, obj=None):
        return self.is_staff

    def has_module_perms(self, app_label):
        return self.is_staff


# ---------------------------------------------------------------------------
# DATASETM  
# ---------------------------------------------------------------------------
class Dataset(models.Model):
    id_dataset = models.AutoField(primary_key=True)
    fk_usuario = models.ForeignKey(
        Usuario, on_delete=models.PROTECT, related_name='datasets',
        db_column='id_usuario',
    )
    nombre = models.CharField(max_length=80)
    version = models.CharField(max_length=20)  # p. ej. "v1.2"
    descripcion = models.CharField(max_length=300, null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'DATASETM'
        constraints = [
            # UNIQUE (nombre, version): "UNIQUE conversión nombre"
            models.UniqueConstraint(
                fields=['nombre', 'version'], name='uq_datasetm_nombre_version',
            ),
        ]

    def __str__(self):
        return f'{self.nombre} {self.version}'


# ---------------------------------------------------------------------------
# IMAGEN 
# ---------------------------------------------------------------------------
class Imagen(models.Model):
    class N1(models.TextChoices):
        PLASTICO = 'PLASTICO', 'Plástico'
        MINERAL = 'MINERAL', 'Mineral'

    class N4(models.TextChoices):
        FRAGMENTO = 'FRAGMENTO', 'Fragmento'
        ESFERA = 'ESFERA', 'Esfera'
        IRREGULAR = 'IRREGULAR', 'Irregular'

    class Fuente(models.TextChoices):
        LABORATORIO = 'LABORATORIO', 'Laboratorio'
        DATASET_SECUNDARIO = 'DATASET_SECUNDARIO', 'Dataset secundario'
        SINTETICA = 'SINTETICA', 'Sintética'

    id_imagen = models.AutoField(primary_key=True)
    fk_dataset = models.ForeignKey(
        Dataset, on_delete=models.PROTECT, related_name='imagenes',
        db_column='id_dataset',
    )
    ruta_archivo = models.FileField(upload_to=ruta_imagen_dataset, max_length=260)
    hash_sha256 = models.CharField(max_length=64, unique=True)  # CHAR(64)
    etiqueta_n1 = models.CharField(max_length=20, choices=N1.choices)
    # Tipo de polímero (PET, PE, PP, PS, PA, ...); NULL si es mineral
    etiqueta_n2 = models.CharField(max_length=20, null=True, blank=True)
    etiqueta_n3 = models.CharField(max_length=20)  # color dominante
    etiqueta_n4 = models.CharField(max_length=20, choices=N4.choices)
    fuente = models.CharField(max_length=20, choices=Fuente.choices)
    fecha_carga = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'IMAGEN'
        constraints = [
            models.CheckConstraint(
                condition=Q(etiqueta_n1__in=['PLASTICO', 'MINERAL']),
                name='ck_imagen_etiqueta_n1',
            ),
            models.CheckConstraint(
                condition=Q(etiqueta_n4__in=['FRAGMENTO', 'ESFERA', 'IRREGULAR']),
                name='ck_imagen_etiqueta_n4',
            ),
            models.CheckConstraint(
                condition=Q(fuente__in=['LABORATORIO', 'DATASET_SECUNDARIO', 'SINTETICA']),
                name='ck_imagen_fuente',
            ),
        ]

    def __str__(self):
        return f'Imagen {self.id_imagen} ({self.hash_sha256[:8]})'


# ---------------------------------------------------------------------------
# MUESTRA  
# ---------------------------------------------------------------------------
class Muestra(models.Model):
    fk_usuario = models.ForeignKey(
        Usuario, on_delete=models.PROTECT, related_name='muestras',
        db_column='id_usuario',
    )
    codigo = models.CharField(max_length=20, unique=True)  # p. ej. COL-2026-001
    punto_monitoreo = models.CharField(max_length=120)
    latitud = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(Decimal('-90')), MaxValueValidator(Decimal('90'))],
    )
    longitud = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(Decimal('-180')), MaxValueValidator(Decimal('180'))],
    )
    fecha_colecta = models.DateField()  # DATE, no DATETIME
    observaciones = models.CharField(max_length=300, null=True, blank=True)
    fecha_registro = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'MUESTRA'
        constraints = [
            models.CheckConstraint(
                condition=Q(latitud__gte=-90, latitud__lte=90),
                name='ck_muestra_latitud',
            ),
            models.CheckConstraint(
                condition=Q(longitud__gte=-180, longitud__lte=180),
                name='ck_muestra_longitud',
            ),
        ]

    def __str__(self):
        return self.codigo


# ---------------------------------------------------------------------------
# ANALISIS  
# ---------------------------------------------------------------------------
class Analisis(models.Model):
    class Estado(models.TextChoices):
        EN_COLA = 'EN_COLA', 'En cola'
        EN_PROCESO = 'EN_PROCESO', 'En proceso'
        COMPLETADO = 'COMPLETADO', 'Completado'
        ERROR = 'ERROR', 'Error'

    fk_muestra = models.ForeignKey(
        Muestra, on_delete=models.PROTECT, related_name='analisis',
        db_column='id_muestra',
    )
    fk_usuario = models.ForeignKey(
        Usuario, on_delete=models.PROTECT, related_name='analisis',
        db_column='id_usuario',
    )
    modelo_version = models.CharField(max_length=20)
    id_tarea = models.CharField(max_length=64, null=True, blank=True)  # tarea Celery
    fecha_analisis = models.DateTimeField(auto_now_add=True)
    ruta_imagen_original = models.FileField(upload_to=ruta_imagen_original, max_length=260)
    ruta_imagen_segmentada = models.FileField(
        upload_to=ruta_imagen_segmentada, max_length=260, null=True, blank=True,
    )
    canal_led = models.CharField(max_length=20)
    tiempo_procesamiento_s = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0'))],
    )
    estado = models.CharField(
        max_length=15, choices=Estado.choices, default=Estado.EN_COLA,
    )

    class Meta:
        db_table = 'ANALISIS'
        verbose_name_plural = 'análisis'
        constraints = [
            models.CheckConstraint(
                condition=Q(tiempo_procesamiento_s__gte=0),
                name='ck_analisis_tiempo_proc',
            ),
            models.CheckConstraint(
                condition=Q(estado__in=['EN_COLA', 'EN_PROCESO', 'COMPLETADO', 'ERROR']),
                name='ck_analisis_estado',
            ),
        ]

    def __str__(self):
        return f'Análisis {self.id_analisis} - {self.estado}'


# ---------------------------------------------------------------------------
# PARTICULA 
# ---------------------------------------------------------------------------
class Particula(models.Model):
    fk_analisis = models.ForeignKey(
        Analisis, on_delete=models.PROTECT, related_name='particulas',
        db_column='id_analisis',
    )

    # Morfología
    area_um2 = models.DecimalField(
        max_digits=12, decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    perimetro_um = models.DecimalField(
        max_digits=12, decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    circularidad = models.DecimalField(
        max_digits=5, decimal_places=4, validators=VALIDADORES_0_1,
    )
    convexidad = models.DecimalField(
        max_digits=5, decimal_places=4, validators=VALIDADORES_0_1,
    )

    # Clasificación jerárquica (Nivel 1 a 4)
    clase_n1 = models.CharField(max_length=20)  # plástico / mineral
    confianza_n1 = models.DecimalField(
        max_digits=5, decimal_places=4, validators=VALIDADORES_0_1,
    )
    clase_n2 = models.CharField(max_length=20, null=True, blank=True)  # polímero
    confianza_n2 = models.DecimalField(
        max_digits=5, decimal_places=4, null=True, blank=True,
        validators=VALIDADORES_0_1,
    )
    clase_n3 = models.CharField(max_length=20)  # color dominante
    confianza_n3 = models.DecimalField(
        max_digits=5, decimal_places=4, validators=VALIDADORES_0_1,
    )
    clase_n4 = models.CharField(max_length=20)  # fragmento / esfera / irregular
    confianza_n4 = models.DecimalField(
        max_digits=5, decimal_places=4, validators=VALIDADORES_0_1,
    )

    class Meta:
        db_table = 'PARTICULA'
        constraints = [
            models.CheckConstraint(
                condition=Q(area_um2__gt=0), name='ck_particula_area',
            ),
            models.CheckConstraint(
                condition=Q(perimetro_um__gt=0), name='ck_particula_perimetro',
            ),
            models.CheckConstraint(
                condition=Q(circularidad__gte=0, circularidad__lte=1),
                name='ck_particula_circularidad',
            ),
            models.CheckConstraint(
                condition=Q(convexidad__gte=0, convexidad__lte=1),
                name='ck_particula_convexidad',
            ),
            models.CheckConstraint(
                condition=Q(confianza_n1__gte=0, confianza_n1__lte=1),
                name='ck_particula_conf_n1',
            ),
            models.CheckConstraint(
                condition=Q(confianza_n2__gte=0, confianza_n2__lte=1),
                name='ck_particula_conf_n2',
            ),
            models.CheckConstraint(
                condition=Q(confianza_n3__gte=0, confianza_n3__lte=1),
                name='ck_particula_conf_n3',
            ),
            models.CheckConstraint(
                condition=Q(confianza_n4__gte=0, confianza_n4__lte=1),
                name='ck_particula_conf_n4',
            ),
        ]

    def __str__(self):
        return f'Partícula {self.id_particula} (análisis {self.fk_analisis_id})'