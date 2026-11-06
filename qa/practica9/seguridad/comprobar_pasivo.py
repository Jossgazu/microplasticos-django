"""Comprobaciones HTTP/TLS pasivas para Practica 9.

Uso: python qa/practica9/seguridad/comprobar_pasivo.py

Solo GET, HEAD y OPTIONS anonimos; nunca envia credenciales, datos personales,
POST, PATCH, DELETE ni ejecuta spiders. Guarda cabeceras seleccionadas y
atributos de cookies SIN sus valores.
"""

from __future__ import annotations

import json
import socket
import ssl
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


BACKEND = "https://microplasticos.duckdns.org"
FRONTEND = "https://microplasticosveee.netlify.app"
ORIGEN_AUTORIZADO = FRONTEND
ORIGEN_EXTERNO = "https://evil.example"
OUTPUT = Path(__file__).with_name("evidencia_pasiva.json")

HEADERS = (
    "access-control-allow-origin",
    "access-control-allow-credentials",
    "access-control-allow-methods",
    "access-control-allow-headers",
    "allow",
    "cache-control",
    "content-security-policy",
    "content-type",
    "cross-origin-opener-policy",
    "location",
    "permissions-policy",
    "referrer-policy",
    "server",
    "strict-transport-security",
    "vary",
    "www-authenticate",
    "x-content-type-options",
    "x-frame-options",
)


class SinRedireccion(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


CLIENTE = build_opener(SinRedireccion())


def atributos_cookie(cadena: str) -> dict:
    """Solo nombre y flags; nunca capturar tokens ni valores de cookies."""
    fragmentos = [item.strip() for item in cadena.split(";")]
    nombre = fragmentos[0].split("=", 1)[0]
    atributos = [valor.lower() for valor in fragmentos[1:]]
    return {
        "nombre": nombre,
        "secure": "secure" in atributos,
        "httponly": "httponly" in atributos,
        "samesite": next((v.split("=", 1)[1] for v in atributos if v.startswith("samesite=")), None),
    }


def consultar(nombre: str, url: str, metodo: str = "GET", cabeceras: dict | None = None) -> dict:
    consulta = {"nombre": nombre, "url": url, "metodo": metodo, "cabeceras_solicitud": cabeceras or {}}
    peticion = Request(url, method=metodo, headers=cabeceras or {})
    try:
        respuesta = CLIENTE.open(peticion, timeout=12)
    except HTTPError as error:
        respuesta = error  # Respuestas 3xx, 4xx, 5xx tambien son evidencia valida.
    except (URLError, TimeoutError, OSError) as error:
        consulta["error"] = f"{type(error).__name__}: {error}"
        return consulta

    try:
        consulta["status"] = respuesta.status
        consulta["cabeceras_respuesta"] = {
            header: respuesta.headers[header]
            for header in HEADERS if respuesta.headers.get(header) is not None
        }
        consulta["cookies"] = [
            atributos_cookie(cadena)
            for cadena in respuesta.headers.get_all("Set-Cookie", [])
        ]
    finally:
        respuesta.close()
    return consulta


def handshake_tls(nombre: str) -> dict:
    informe = {"hostname": nombre}
    try:
        with socket.create_connection((nombre, 443), timeout=8) as conexion:
            with ssl.create_default_context().wrap_socket(conexion, server_hostname=nombre) as tls:
                certificado = tls.getpeercert()
                informe.update({
                    "tls_version_negociada": tls.version(),
                    "cipher_negociado": tls.cipher()[0] if tls.cipher() else None,
                    "certificado_valido_desde": certificado.get("notBefore"),
                    "certificado_valido_hasta": certificado.get("notAfter"),
                    "verificacion_certificado": "correcta",
                })
    except (ssl.SSLError, OSError) as error:
        informe["error"] = f"{type(error).__name__}: {error}"
        informe["verificacion_certificado"] = "no concluida"
    return informe


def ejecutar() -> dict:
    pruebas = [
        consultar("frontend_inicio_https", f"{FRONTEND}/"),
        consultar("backend_healthz_https", f"{BACKEND}/healthz/"),
        consultar("frontend_redirect_http", "http://microplasticosveee.netlify.app/", "HEAD"),
        consultar("backend_redirect_http", "http://microplasticos.duckdns.org/healthz/", "HEAD"),
        consultar("backend_admin_login", f"{BACKEND}/admin/login/"),
        consultar("backend_muestras_anonimo", f"{BACKEND}/api/v1/muestras/"),
        consultar("backend_admin_usuarios_anonimo", f"{BACKEND}/api/v1/admin/usuarios/"),
        consultar("backend_schema_anonimo", f"{BACKEND}/api/schema/", "HEAD"),
        consultar(
            "backend_imagen_conocida_anonimo",
            f"{BACKEND}/media/analisis/originales/LL_C13.png", "HEAD",
        ),
        consultar(
            "cors_get_frontend_permitido",
            f"{BACKEND}/api/v1/muestras/", cabeceras={"Origin": ORIGEN_AUTORIZADO},
        ),
        consultar(
            "cors_get_externo",
            f"{BACKEND}/api/v1/muestras/", cabeceras={"Origin": ORIGEN_EXTERNO},
        ),
        consultar(
            "cors_options_frontend_permitido",
            f"{BACKEND}/api/v1/muestras/", "OPTIONS",
            {"Origin": ORIGEN_AUTORIZADO, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"},
        ),
        consultar(
            "cors_options_externo",
            f"{BACKEND}/api/v1/muestras/", "OPTIONS",
            {"Origin": ORIGEN_EXTERNO, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"},
        ),
    ]
    return {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "metodologia": "Requests anonimos puntuales. GET, HEAD, OPTIONS. TLS con verificacion del certificado del sistema.",
        "pruebas": pruebas,
        "tls": [handshake_tls("microplasticos.duckdns.org"), handshake_tls("microplasticosveee.netlify.app")],
    }


if __name__ == "__main__":
    informe = ejecutar()
    OUTPUT.write_text(json.dumps(informe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ejecutadas = sum("status" in p for p in informe["pruebas"])
    print(f"{ejecutadas}/{len(informe['pruebas'])} consultas HTTP con respuesta. Evidencia: {OUTPUT}")
    for prueba in informe["pruebas"]:
        print(f"{prueba['nombre']}: HTTP {prueba.get('status', 'ERROR')}")
    for prueba in informe["tls"]:
        print(f"TLS {prueba['hostname']}: {prueba.get('tls_version_negociada', prueba.get('error', 'desconocido'))}")
