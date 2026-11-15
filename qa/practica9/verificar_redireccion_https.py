"""Smoke HTTP no destructivo tras desplegar router web -> HTTPS.

No sigue redirects ni descarga imágenes; realiza HEAD/GET y cierra respuestas.
Produce salida JSON para el expediente de la Práctica 9.
"""
import datetime
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

DOMAIN = "microplasticos.duckdns.org"
HOST = f"https://{DOMAIN}"


class SinRedireccion(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def comprobar(nombre, metodo, url):
    entrada = {"prueba": nombre, "metodo": metodo}
    solicitud = Request(url, method=metodo, headers={"User-Agent": "UCSM-PFC9-ReadOnly/1.0"})
    try:
        try:
            respuesta = build_opener(SinRedireccion()).open(solicitud, timeout=12)
        except HTTPError as exc:
            respuesta = exc
        entrada.update(
            http=respuesta.status,
            server=respuesta.headers.get("Server"),
            location=respuesta.headers.get("Location"),
        )
        respuesta.close()
    except (URLError, TimeoutError) as exc:
        entrada["error"] = type(exc).__name__
    return entrada


def main():
    casos = [
        comprobar("http_redirect", "HEAD", f"http://{DOMAIN}/healthz/"),
        comprobar("https_health", "GET", f"{HOST}/healthz/"),
        comprobar(
            "legacy_media",
            "HEAD",
            f"{HOST}/media/analisis/originales/LL_C13.png",
        ),
        comprobar("private_anonymous", "HEAD", f"{HOST}/api/v1/private-media/analisis/999/original/"),
    ]
    valores = {c["prueba"]: c for c in casos}
    redirect = valores["http_redirect"]
    correcto = (
        redirect.get("http") in (301, 308)
        and redirect.get("location") == f"{HOST}/healthz/"
        and valores["https_health"].get("http") == 200
        and valores["https_health"].get("server", "").lower().startswith("nginx")
        and valores["legacy_media"].get("http") in (403, 404, 410)
        and valores["private_anonymous"].get("http") == 401
    )
    print(
        json.dumps(
            {
                "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "origen": "Prueba HTTP pública sin credenciales",
                "resultados": casos,
                "conclusion": "CONFORME" if correcto else "NO_CONFORME",
                "limite": "No comprueba autorización propietario/tercero ni carga k6.",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if correcto else 1


if __name__ == "__main__":
    sys.exit(main())
