"""Verifica routers del dominio en un JSON de docker inspect (solo lectura).

VPS: docker ps -q | xargs -r docker inspect | python3 qa/practica9/verificar_router_traefik.py
No imprime secretos, IP privadas ni variables de entorno.
"""
import json
import sys


DOMAIN = "microplasticos.duckdns.org"


def auditar(contenedores):
    routers = []
    for cont in contenedores:
        labels = cont.get("Config", {}).get("Labels") or {}
        name = str(cont.get("Name", "?")).lstrip("/")
        for key, rule in labels.items():
            if not (key.startswith("traefik.http.routers.") and
                    key.endswith(".rule") and f"Host(`{DOMAIN}`)" in rule):
                continue
            base = key[:-5]
            servicio = labels.get(base + ".service", "")
            routers.append({
                "contenedor": name,
                "router": base.removeprefix("traefik.http.routers."),
                "servicio": servicio,
                "puerto": labels.get(
                    f"traefik.http.services.{servicio}.loadbalancer.server.port"),
                "entrypoints": labels.get(base + ".entrypoints"),
            })
    ok = (
        len(routers) == 1 and
        "nginx" in routers[0]["contenedor"] and
        routers[0]["puerto"] == "80" and
        routers[0]["entrypoints"] == "websecure"
    )
    return ok, routers


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, list):
            raise ValueError("Se esperaba una lista de contenedores Docker")
    except ValueError as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        sys.exit(2)
    conforme, encontrados = auditar(data)
    print(json.dumps({
        "dominio": DOMAIN, "routers": encontrados,
        "cantidad": len(encontrados),
        "veredicto": "CONFORME" if conforme else "NO_CONFORME",
    }, ensure_ascii=False, indent=2))
    sys.exit(0 if conforme else 1)
