"""Configuración aislada para ejecutar pruebas sin depender de PostgreSQL."""

from .settings import *  # noqa: F401,F403
from .settings import REST_FRAMEWORK as BASE_REST_FRAMEWORK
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

# Los tests funcionales comparten IP (127.0.0.1) y ejecutan decenas de logins:
# evitar falsos 429 por acumulación entre casos. Las pruebas dedicadas de
# seguridad fuerzan límites pequeños mediante @override_settings.
REST_FRAMEWORK = {
    **BASE_REST_FRAMEWORK,
    "DEFAULT_THROTTLE_RATES": {
        **BASE_REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
        "auth_register": "10000/hour",
        "auth_login": "10000/min",
        "auth_refresh": "10000/min",
        "auth_logout": "10000/min",
        "auth_csrf": "10000/min",
    },
}

STORAGES = {
    **BASE_STORAGES,
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}
