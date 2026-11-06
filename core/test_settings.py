"""Configuración aislada para ejecutar pruebas sin depender de PostgreSQL."""

from .settings import *  # noqa: F401,F403
from .settings import STORAGES as BASE_STORAGES

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
# La suite histórica verifica la implementación síncrona; pruebas adicionales
# activan ANALISIS_ASINCRONO para comprobar el despacho sin Redis externo.
ANALISIS_ASINCRONO = False
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
HISTORIAL_CACHE_SEGUNDOS = 0
DATASETS_ANALISIS_CACHE_SEGUNDOS = 0
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}

STORAGES = {
    **BASE_STORAGES,
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}
