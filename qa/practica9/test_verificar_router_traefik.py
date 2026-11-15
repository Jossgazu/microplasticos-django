"""Pruebas sintéticas del verificador de routers; NO son pruebas VPS."""
import unittest

from qa.practica9.verificar_router_traefik import DOMAIN, auditar


def contenedor(nombre, routers, redirect=False):
    labels = {}
    for router, entrypoint, servicio, puerto in routers:
        pref = "traefik.http.routers." + router
        labels[pref + ".rule"] = f"Host(`{DOMAIN}`)"
        labels[pref + ".entrypoints"] = entrypoint
        labels[pref + ".service"] = servicio
        labels["traefik.http.services." + servicio + ".loadbalancer.server.port"] = puerto
        if redirect:
            labels[pref + ".middlewares"] = "microplasticos-redirect-https"
    if redirect:
        labels["traefik.http.middlewares.microplasticos-redirect-https.redirectscheme.scheme"] = "https"
        labels["traefik.http.middlewares.microplasticos-redirect-https.redirectscheme.permanent"] = "true"
    return {"Name": nombre, "Config": {"Labels": labels}}


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.https = ("microplasticos-https", "websecure", "microplasticos-service", "80")
        self.http = ("microplasticos-http", "web", "microplasticos-service", "80")
        self.correcto = [
            contenedor("app-nginx-1", [self.https]),
            contenedor("app-nginx-1", [self.http], redirect=True),
        ]

    def test_router_http_mas_https_son_conformes(self):
        self.assertTrue(auditar(self.correcto)[0])

    def test_solo_https_no_cubre_redireccion(self):
        self.assertFalse(auditar(self.correcto[:1])[0])

    def test_router_extra_backend_es_inseguro(self):
        tercero = contenedor(
            "app-backend-1",
            [("backend-websecure", "websecure", "django", "8000")],
        )
        self.assertFalse(auditar(self.correcto + [tercero])[0])

    def test_http_sin_redirect_es_no_conforme(self):
        sin_middleware = [self.correcto[0], contenedor("app-nginx-1", [self.http])]
        self.assertFalse(auditar(sin_middleware)[0])


if __name__ == "__main__":
    unittest.main()
