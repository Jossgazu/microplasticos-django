"""Smoke HTTP no destructivo para el cierre del hallazgo de /media/.

Uso: python scripts/verificar_bloqueo_media.py --base https://microplasticos.duckdns.org
No descarga imágenes ni archivos privados: solicita únicamente cabeceras.
"""

import argparse
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def cabecera(url):
    request = Request(url, method="HEAD", headers={"User-Agent": "PFC-Media-QA/1.0"})
    try:
        with urlopen(request, timeout=15) as response:
            return response.status
    except HTTPError as error:
        return error.code
    except URLError as error:
        raise RuntimeError(f"No se pudo conectar: {type(error.reason).__name__}") from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, help="Dominio backend HTTPS, sin ruta final")
    parser.add_argument(
        "--legacy",
        default="/media/analisis/originales/LL_C13.png",
        help="Ruta completa de un archivo antiguo conocido que antes devolvía 200",
    )
    args = parser.parse_args()
    base = args.base.rstrip("/")
    if not base.startswith("https://") or not args.legacy.startswith("/media/"):
        parser.error("Use HTTPS y una ruta heredada que comience con /media/")

    legacy_code = cabecera(base + args.legacy)
    private_code = cabecera(base + "/api/v1/private-media/analisis/999/original/")
    success = legacy_code in (403, 404, 410) and private_code in (401, 403)
    print(json.dumps({
        "dominio": base,
        "legacy": {"http": legacy_code, "esperado": [403, 404, 410]},
        "private_anonymous": {"http": private_code, "esperado": [401, 403]},
        "resultado": "APROBADO" if success else "FALLIDO",
        "nota": "HEAD: no se descargó el contenido. Una ruta estática que evada Nginx debe corregirse en el proxy.",
    }, indent=2, ensure_ascii=False))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
