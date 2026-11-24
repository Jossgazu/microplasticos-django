"""
URL configuration for core project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

from apps.api.private_media import (
    analisis_private_media,
    dataset_private_media,
    entrenamiento_private_media,
)
from apps.api.private_media_derivados import analisis_private_media_derivado

from .health import healthz

urlpatterns = [
    path('healthz/', healthz, name='healthz'),
    path('admin/', admin.site.urls),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path(
        'api/docs/swagger/',
        SpectacularSwaggerView.as_view(url_name='schema'),
        name='swagger-ui',
    ),
    path(
        'api/docs/redoc/',
        SpectacularRedocView.as_view(url_name='schema'),
        name='redoc',
    ),
    path(
        'api/v1/private-media/analisis/<int:id_analisis>/<str:tipo>/<str:variante>/',
        analisis_private_media_derivado,
        name='analisis-private-media-derivado',
    ),
    path(
        'api/v1/private-media/analisis/<int:id_analisis>/<str:tipo>/',
        analisis_private_media,
        name='analisis-private-media',
    ),
    path(
        'api/v1/private-media/datasets/<int:id_dataset>/archivo/',
        dataset_private_media,
        name='dataset-private-media',
    ),
    path(
        'api/v1/private-media/entrenamientos/<int:id_entrenamiento>/modelo/',
        entrenamiento_private_media,
        name='entrenamiento-private-media',
    ),
    path('api/v1/', include('apps.api.urls')),
]
