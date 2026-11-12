"""Pruebas de migración sobre PostgreSQL real, aisladas de producción.

Solo para el job CI con un servicio postgres efímero. La base usada por los
tests recibe el prefijo `test_` de Django y nunca usa credenciales reales.
"""

import os

from .test_settings import *  # noqa: F401,F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DATABASE_NAME"],
        "USER": os.environ["DATABASE_USER"],
        "PASSWORD": os.environ["DATABASE_PASSWORD"],
        "HOST": os.environ["DATABASE_HOST"],
        "PORT": os.environ["DATABASE_PORT"],
    }
}
