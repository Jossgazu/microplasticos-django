"""QA exclusivamente local. No activar en producción ni publicar en Dokploy."""
import os as _os

from .settings import BASE_DIR
from .test_settings import *  # noqa: F401,F403

DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': BASE_DIR / 'qa' / 'practica9' / 'rendimiento' / 'cp_qa_v2_20261110.sqlite3'}}
MEDIA_ROOT = BASE_DIR / 'qa' / 'practica9' / 'rendimiento' / 'media_qa_v2_20261110'
ALLOWED_HOSTS = ['127.0.0.1','localhost']
CSRF_TRUSTED_ORIGINS = ['http://127.0.0.1:19000']
ANALISIS_ASINCRONO = False
MODEL_PATH = BASE_DIR / 'code' / 'bestv2' / 'best.pt'
MODEL_VERSION = 'bestv2-seg-20261110'
MODEL_DEVICE = 'cpu'
MODEL_SHA256 = '614d74c090db468c86f1ad43f649010c1cad27cdeab934c5fd526e7253075bb5'
DEBUG=True
AUTH_REFRESH_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False
SESSION_COOKIE_SECURE=False

# Repetición opcional con PostgreSQL aislado para evitar los locks de SQLite.

if _os.environ.get('PFC_QA_PG_PORT'):
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': 'pfcqa', 'USER': 'pfcqa',
        'PASSWORD': _os.environ['PFC_QA_PG_PASSWORD'],
        'HOST': '127.0.0.1', 'PORT': _os.environ['PFC_QA_PG_PORT'],
    }}
