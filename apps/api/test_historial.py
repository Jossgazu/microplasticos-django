"""El historial en Redis no cruza usuarios y funciona sin caché disponible."""

from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from .services.historial import historial_en_cache, invalidar_historial


@override_settings(
    HISTORIAL_CACHE_SEGUNDOS=30,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class HistorialCacheTests(SimpleTestCase):
    def setUp(self):
        self.request = Request(APIRequestFactory().get("/api/v1/analisis/?estado=COMPLETADO"))
        self.contador = 0

    def consultar(self):
        self.contador += 1
        return [{"contador": self.contador}]

    def test_segundo_acceso_usa_cache_y_cambio_de_revision_invalida(self):
        primero = historial_en_cache(1234, self.request, self.consultar)
        segundo = historial_en_cache(1234, self.request, self.consultar)
        self.assertEqual(primero, segundo)
        self.assertEqual(self.contador, 1)
        invalidar_historial(1234)
        nuevo = historial_en_cache(1234, self.request, self.consultar)
        self.assertEqual(nuevo, [{"contador": 2}])

    def test_separa_usuarios_y_parametros_de_filtro(self):
        historial_en_cache(11, self.request, self.consultar)
        historial_en_cache(12, self.request, self.consultar)
        request_otro_filtro = Request(APIRequestFactory().get("/api/v1/analisis/?estado=ERROR"))
        historial_en_cache(11, request_otro_filtro, self.consultar)
        self.assertEqual(self.contador, 3)
        historial_en_cache(11, self.request, self.consultar)
        self.assertEqual(self.contador, 3)

    def test_si_redis_falla_se_consulta_base_de_datos(self):
        with patch("apps.api.services.historial.cache.get", side_effect=ConnectionError("redis offline")):
            resultado = historial_en_cache(1234, self.request, self.consultar)
        self.assertEqual(resultado, [{"contador": 1}])
        with patch("apps.api.services.historial.cache.set", side_effect=ConnectionError("redis offline")):
            resultado = historial_en_cache(1235, self.request, self.consultar)
        self.assertEqual(resultado, [{"contador": 2}])
        with patch("apps.api.services.historial.cache.set", side_effect=ConnectionError("redis offline")):
            invalidar_historial(1235)

    @override_settings(HISTORIAL_CACHE_SEGUNDOS=0)
    def test_cache_desactivada_no_acumula_resultados(self):
        self.assertEqual(historial_en_cache(3, self.request, self.consultar), [{"contador": 1}])
        self.assertEqual(historial_en_cache(3, self.request, self.consultar), [{"contador": 2}])
        invalidar_historial(3)

    def test_no_guarda_listas_mayores_de_200(self):
        def muchos():
            self.contador += 1
            return list(range(201))

        historial_en_cache(999, self.request, muchos)
        historial_en_cache(999, self.request, muchos)
        self.assertEqual(self.contador, 2)
