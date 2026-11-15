"""Una única ejecución E2E con DOS usuarios sintéticos QA propios.

No enumera IDs ajenos, no usa credenciales reales ni desactiva CSRF.
Credenciales/tokens solo en memoria; la evidencia contiene códigos HTTP.
Deja cuentas/muestra/dataset/imagen sintéticos para limpieza administrativa.

Uso: python qa/practica9/e2e_media_qa_produccion.py --run-production-once
"""

import argparse
import datetime as dt
import io
import json
import secrets
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageDraw

BASE = "https://microplasticos.duckdns.org"
OUTPUT = Path("evidencias_practica9_2026-11-13/CP-26/e2e_produccion_post_proxy_2026-11-15")


def elemento(respuesta):
    try:
        datos = respuesta.json()
    except ValueError:
        return {}
    if not isinstance(datos, dict):
        return {}
    # StandardAPIView devuelve {success, status, results}.
    # Mantener compatibilidad con respuestas anidadas 'data'.
    return datos.get("results", datos.get("data", datos))


def get(sesion, path, token=None, stream=False):
    cabeceras = {"Accept": "application/json"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    return sesion.get(BASE + path, headers=cabeceras, timeout=15, stream=stream)


def post(sesion, path, payload=None, token=None, files=None):
    cabeceras = {"Origin": BASE, "Referer": BASE + "/"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    if "csrf" in sesion.__dict__:
        cabeceras["X-CSRFToken"] = sesion.csrf
    if files is not None:
        return sesion.post(
            BASE + path, data=payload, files=files,
            headers=cabeceras, timeout=30,
        )
    return sesion.post(
        BASE + path, json=payload, headers=cabeceras, timeout=15,
    )


def evidencia(steps, name, resp, expected, **details):
    record = {
        "utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "operacion": name,
        "http": resp.status_code,
        "esperados": list(expected),
        "conforme": resp.status_code in expected,
        **details,
    }
    steps.append(record)
    return record["conforme"]


def crear_qa(alias, suffix, steps):
    sesion = requests.Session()
    sesion.headers.update({"User-Agent": "UCSM-PFC-Practica9-E2E/1.0"})
    sesion.csrf = ""
    csrf = get(sesion, "/api/v1/auth/csrf/")
    if not evidencia(steps, f"{alias}: GET csrf", csrf, (200,)):
        raise RuntimeError(f"fallo csrf {alias}")
    sesion.csrf = elemento(csrf).get("csrfToken") or csrf.json().get("csrfToken", "")
    if not sesion.csrf:
        raise RuntimeError(f"no existe csrfToken {alias}")
    nombre = f"pfcqa{suffix}{alias.lower()}"
    correo = f"{nombre}@example.com"
    # Password no registrado ni guardado en disco
    clave = "A9!" + secrets.token_urlsafe(23) + "z"
    registro = post(sesion, "/api/v1/auth/registro/", {
        "nombre_completo": f"QA {alias} Sintetico",
        "email": correo,
        "password": clave,
    })
    if not evidencia(steps, f"{alias}: POST registro", registro, (201,), email_qa=correo):
        raise RuntimeError(f"fallo registro {alias}")
    info = elemento(registro)
    usuario = info.get("user", {})
    access = info.get("access")
    if not access:
        raise RuntimeError(f"registro no devolvio access {alias}")
    # Comprobar login con el CSRF real en la misma sesión, nunca omitirlo
    login = post(sesion, "/api/v1/auth/token/", {"email": correo, "password": clave})
    if not evidencia(steps, f"{alias}: POST token", login, (200,)):
        raise RuntimeError(f"fallo login {alias}")
    access = elemento(login).get("access", access)
    perfil = get(sesion, "/api/v1/auth/perfil/", access)
    evidencia(steps, f"{alias}: GET perfil propio", perfil, (200,))
    return sesion, access, {"email": correo, "id": usuario.get("id_usuario")}


def imagen_sintetica():
    obj = Image.new("RGB", (96, 96), "white")
    pincel = ImageDraw.Draw(obj)
    pincel.line([(12, 24), (79, 69)], fill=(40, 80, 105), width=2)
    blob = io.BytesIO()
    obj.save(blob, format="PNG")
    blob.seek(0)
    return blob


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-production-once", action="store_true")
    args = parser.parse_args()
    if not args.run_production_once:
        parser.error("Sin --run-production-once no se realizan cambios de producción")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    anterior = OUTPUT / "resultado_sanitizado.json"
    if anterior.exists():
        try:
            ya_creado = json.loads(anterior.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SystemExit("Existe evidencia anterior ilegible: no repetir producción")
        if ya_creado.get("cuentas_creadas") or ya_creado.get("recursos_creados"):
            raise SystemExit(
                "QA ya ejecutado: existen cuentas/recursos en producción. "
                "No crear duplicados; revisar limpieza pendiente."
            )
    steps = []
    state = {
        "inicio_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "entorno": BASE,
        "tipo": "QA sintético de una sola ejecución",
        "cuentas_creadas": [],
        "recursos_creados": [],
        "notas": [
            "No se descargan archivos privados en las pruebas de estado.",
            "No se utilizaron identificadores de otras cuentas.",
            "Las credenciales/JWT se mantuvieron únicamente en memoria.",
        ],
    }
    try:
        suffix = dt.datetime.now(dt.timezone.utc).strftime("%m%d") + secrets.token_hex(3)
        owner, auth_owner, u_owner = crear_qa("OWNER", suffix, steps)
        state["cuentas_creadas"].append(u_owner)
        foreign, auth_foreign, u_foreign = crear_qa("FOREIGN", suffix, steps)
        state["cuentas_creadas"].append(u_foreign)

        codigo = f"QA-{secrets.token_hex(4).upper()}"  # <=20
        fecha = dt.datetime.now(dt.timezone(dt.timedelta(hours=-5))).date().isoformat()
        muestra_resp = post(
            owner, "/api/v1/muestras/",
            {"codigo": codigo, "fecha_colecta": fecha,
             "punto_monitoreo": "Punto QA", "latitud": None,
             "longitud": None, "observaciones": "SOLO QA"},
            auth_owner,
        )
        if not evidencia(steps, "OWNER: crear muestra", muestra_resp, (201,)):
            raise RuntimeError("crear muestra falló")
        muestra_id = elemento(muestra_resp).get("id_muestra")
        if not isinstance(muestra_id, int):
            raise RuntimeError("no hay id_muestra")
        state["recursos_creados"].append({"tipo": "muestra", "id": muestra_id, "codigo": codigo})

        lote_resp = post(
            owner, "/api/v1/datasets-analisis/",
            {"id_muestra": muestra_id, "nombre": f"QA E2E {codigo}"},
            auth_owner,
        )
        if not evidencia(steps, "OWNER: crear lote Plan B", lote_resp, (201,)):
            raise RuntimeError("crear dataset falló")
        dataset_id = elemento(lote_resp).get("id_dataset")
        if not isinstance(dataset_id, int):
            raise RuntimeError("no hay id_dataset")
        state["recursos_creados"].append({"tipo": "dataset", "id": dataset_id})

        r_lote_owner = get(owner, f"/api/v1/datasets-analisis/{dataset_id}/", auth_owner)
        evidencia(steps, "OWNER: dataset propio", r_lote_owner, (200,))
        r_lote_ajeno = get(foreign, f"/api/v1/datasets-analisis/{dataset_id}/", auth_foreign)
        evidencia(steps, "FOREIGN: dataset ajeno", r_lote_ajeno, (404,))

        imagen = imagen_sintetica()
        carga = post(
            owner, "/api/v1/analisis/",
            {"muestra_id": str(muestra_id), "dataset_id": str(dataset_id),
             "canal_led": "BLANCO"},
            auth_owner,
            files={"imagen": ("pfc_qa_sintetica.png", imagen, "image/png")},
        )
        if not evidencia(steps, "OWNER: POST analisis unico", carga, (201, 202)):
            raise RuntimeError("carga de analisis falló")
        analisis_id = elemento(carga).get("id_analisis")
        if not isinstance(analisis_id, int):
            raise RuntimeError("no hay id_analisis")
        state["recursos_creados"].append({"tipo": "analisis", "id": analisis_id})

        # Prueba de acceso a la MISMA imagen QA, no a archivos de terceros
        ruta = f"/api/v1/private-media/analisis/{analisis_id}/original/"
        for alias, sess, token, esperado in (
            ("OWNER", owner, auth_owner, (200,)),
            ("FOREIGN", foreign, auth_foreign, (404,)),
            ("ANON", requests.Session(), None, (401,)),
        ):
            res = get(sess, ruta, token, stream=True)
            evidencia(steps, f"{alias}: imagen QA privada", res, esperado,
                      tipo=res.headers.get("Content-Type", "").split(";")[0])
            res.close()

        limite = time.monotonic() + 90
        estado = None
        while time.monotonic() < limite:
            res = get(owner, f"/api/v1/analisis/{analisis_id}/", auth_owner)
            if res.status_code != 200:
                evidencia(steps, "OWNER: sondeo análisis", res, (200,))
                break
            estado = elemento(res).get("estado")
            if estado in ("COMPLETADO", "ERROR"):
                break
            time.sleep(5)
        steps.append({
            "operacion": "OWNER: estado final análisis",
            "estado": estado,
            "limite_s": 90,
            "conforme": estado == "COMPLETADO",
        })
        resp_pdf = get(owner, f"/api/v1/datasets-analisis/{dataset_id}/reporte/pdf/", auth_owner, stream=True)
        evidencia(steps, "OWNER: reporte PDF", resp_pdf, (200,) if estado == "COMPLETADO" else (200, 409),
                  tipo=resp_pdf.headers.get("Content-Type", "").split(";")[0])
        resp_pdf.close()
        ajeno_pdf = get(foreign, f"/api/v1/datasets-analisis/{dataset_id}/reporte/pdf/", auth_foreign, stream=True)
        evidencia(steps, "FOREIGN: PDF ajeno", ajeno_pdf, (404,))
        ajeno_pdf.close()
    except Exception as exc:
        # No incluir tokens ni respuestas HTTP completas en el error
        state["error"] = str(exc)[:170]
    finally:
        state["fin_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
        state["pasos"] = steps
        state["aprobados"] = sum(s.get("conforme") is True for s in steps)
        state["fallidos"] = sum(s.get("conforme") is False for s in steps)
        state["limpieza_pendiente"] = state["cuentas_creadas"] + state["recursos_creados"]
        salida = OUTPUT / "resultado_sanitizado.json"
        salida.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "archivo": salida.as_posix(),
            "aprobados": state["aprobados"],
            "fallidos": state["fallidos"],
            "error": state.get("error"),
            "cuentas_qa_creadas": len(state["cuentas_creadas"]),
            "objetos_qa_creados": len(state["recursos_creados"]),
        }, ensure_ascii=False))
    return 0 if not state.get("error") and not state["fallidos"] else 1


if __name__ == "__main__":
    sys.exit(main())
