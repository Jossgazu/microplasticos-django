#!/usr/bin/env python3
"""CP-25: validación read-only en Django recuperado (no en producción).

Consulta HTTP a través del Nginx aislado y compara imagen privada con la
copia restaurada. No persiste JWT, contraseñas, contenido PDF ni multimedia.
"""
import hashlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
import django

django.setup()

from django.db import connection
from apps.api.models import Analisis, Dataset, Muestra, Particula, Usuario
from rest_framework_simplejwt.tokens import AccessToken


def registrar(**campos):
    print("CP25_JSON=" + json.dumps(campos, ensure_ascii=False, sort_keys=True), flush=True)


def get(ruta, token=None, timeout=45):
    headers = {"Host": "localhost", "Accept": "*/*", "User-Agent": "CP25-Restore-Offline/1.0"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = Request("http://nginx" + ruta, headers=headers, method="GET")
    comienzo = time.monotonic()
    try:
        with urlopen(req, timeout=timeout) as response:
            body = response.read(30_000_000)
            return response.status, response.headers.get("Content-Type", ""), body, round(time.monotonic() - comienzo, 3)
    except HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read(1024), round(time.monotonic() - comienzo, 3)


def _percentil(valores, porcentaje):
    """Percentil nearest-rank: documentar exactamente como se calcula."""
    if not valores:
        return None
    orden = sorted(valores)
    return round(orden[max(0, ceil(len(orden) * porcentaje / 100) - 1)] * 1000, 2)


def _etapa_carga(nombre, vus, duracion, token, dataset_id):
    """Lecturas autorizadas y anonimas SOLO a Nginx de la red Docker aislada.

    Maximo 12 hilos, 8 segundos por etapa, timeout 8 segundos y una pausa
    de 0.5 s por VU. Un 5xx/timeout detiene las etapas siguientes. Esto NO
    prueba YOLO ni una saturacion destructiva del VPS de produccion.
    """
    stop = Event()
    fin = time.monotonic() + duracion
    inicio = time.monotonic()
    ruta = f"/api/v1/datasets-analisis/{dataset_id}/"

    def virtual_user(indice):
        observaciones = []
        numero = 0
        while time.monotonic() < fin and not stop.is_set():
            # Alternar salud con consultas reales de dataset QA autenticado.
            # No solicitar PDF en un bucle de carga ni acceder a terceros.
            es_dataset = (indice + numero) % 4 == 0
            recurso = "dataset_qa" if es_dataset else "healthz"
            try:
                codigo, _, _, segundos = get(
                    ruta if es_dataset else "/healthz/",
                    token if es_dataset else None,
                    timeout=8,
                )
                correcto = codigo == 200
            except (OSError, TimeoutError, ValueError):
                codigo, segundos, correcto = 0, 8.0, False
            observaciones.append((recurso, codigo, segundos, correcto))
            if codigo == 0 or codigo >= 500:
                stop.set()
                break
            numero += 1
            time.sleep(0.5)
        return observaciones

    with ThreadPoolExecutor(max_workers=vus) as ejecutor:
        resultados = [ejecutor.submit(virtual_user, indice) for indice in range(vus)]
        datos = [entrada for futuro in resultados for entrada in futuro.result()]

    duracion_real = max(time.monotonic() - inicio, 0.001)
    latencias = [fila[2] for fila in datos]
    errores = [fila for fila in datos if not fila[3]]
    conteo = len(datos)
    resumen = {
        "perfil": nombre,
        "vus": vus,
        "duracion_objetivo_s": duracion,
        "duracion_real_s": round(duracion_real, 2),
        "solicitudes": conteo,
        "http_200": conteo - len(errores),
        "errores": len(errores),
        "errores_5xx": sum(1 for fila in datos if fila[1] >= 500),
        "timeouts": sum(1 for fila in datos if fila[1] == 0),
        "error_pct": round(100 * len(errores) / conteo, 2) if conteo else None,
        "rps": round(conteo / duracion_real, 2),
        "p50_ms": _percentil(latencias, 50),
        "p95_ms": _percentil(latencias, 95),
        "p99_ms": _percentil(latencias, 99),
        "muestras_dataset": sum(1 for fila in datos if fila[0] == "dataset_qa"),
        "muestras_healthz": sum(1 for fila in datos if fila[0] == "healthz"),
        "umbral_referencial_rnf03_p95_2s": bool(latencias) and _percentil(latencias, 95) <= 2000,
        "corte_seguridad": stop.is_set(),
        "entorno": "replica_aislada_sin_puertos",
    }
    print("CP19_JSON=" + json.dumps(resumen, sort_keys=True), flush=True)
    return not stop.is_set() and conteo > 0 and not errores


def carga_aislada():
    """Stress + peak en la replica: no publica puertos, no realiza escrituras."""
    uid = int(os.environ.get("CP25_QA_USER_ID", "14"))
    did = int(os.environ.get("CP25_QA_DATASET_ID", "807"))
    usuario = Usuario.objects.filter(pk=uid, activo=True).first()
    if usuario is None or not Dataset.objects.filter(pk=did, fk_usuario_id=uid).exists():
        print('CP19_JSON={"estado":"NO_APLICABLE","motivo":"sin_dataset_qa"}', flush=True)
        return 32
    token = AccessToken.for_user(usuario)  # JWT exclusivo de replica, solo RAM
    perfiles = [
        ("stress_1vu", 1, 8),
        ("stress_3vu", 3, 8),
        ("stress_6vu", 6, 8),
        ("stress_10vu", 10, 8),
        ("peak_base_2vu", 2, 8),
        ("peak_burst_12vu", 12, 8),
        ("peak_recovery_2vu", 2, 8),
    ]
    for nombre, vus, duracion in perfiles:
        if not _etapa_carga(nombre, vus, duracion, token, did):
            print('CP19_JSON={"estado":"INTERRUMPIDO_POR_SEGURIDAD","proximo_perfil":"cancelado"}', flush=True)
            return 33
    print('CP19_JSON={"estado":"COMPLETADO_EN_REPLICA","no_equivale_a_prueba_de_yolo_ni_30vu_10min":true}', flush=True)
    return 0


def main():
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM django_migrations")
        migrations = int(cursor.fetchone()[0])
    counts = {
        "migraciones": migrations,
        "usuarios": Usuario.objects.count(),
        "muestras": Muestra.objects.count(),
        "datasets": Dataset.objects.count(),
        "analisis": Analisis.objects.count(),
        "particulas": Particula.objects.count(),
    }
    registrar(paso="base_recuperada", resultado="OK", conteos=counts)
    if migrations < 1 or counts["muestras"] < 1:
        registrar(paso="integridad_bd", resultado="ERROR", razon="sin migraciones o sin muestras")
        return 11

    code, ct, data, sec = get("/healthz/")
    ok = code == 200 and b'"ok"' in data
    registrar(paso="healthz_via_nginx", resultado="OK" if ok else "ERROR", http=code, segundos=sec)
    if not ok:
        return 12

    code, ct, data, sec = get("/admin/login/")
    ok = code == 200 and b"<html" in data.lower()
    registrar(paso="admin_login", resultado="OK" if ok else "ERROR", http=code, segundos=sec)
    if not ok:
        return 13

    user_id = int(os.environ.get("CP25_QA_USER_ID", "14"))
    dataset_id = int(os.environ.get("CP25_QA_DATASET_ID", "807"))
    analisis_id = int(os.environ.get("CP25_QA_ANALISIS_ID", "192"))
    user = Usuario.objects.filter(pk=user_id, activo=True).first()
    dataset = Dataset.objects.filter(pk=dataset_id, fk_usuario_id=user_id).first()
    analisis = Analisis.objects.filter(pk=analisis_id, fk_usuario_id=user_id, fk_dataset_id=dataset_id).first()
    if not all([user, dataset, analisis]):
        registrar(
            paso="identificadores_qa",
            resultado="NO_APLICABLE",
            razon="El dump no contiene el conjunto de recursos QA indicado",
            usuario_qa=user_id, dataset_qa=dataset_id, analisis_qa=analisis_id,
        )
        return 15
    registrar(paso="identificadores_qa", resultado="OK", usuario_qa=user_id, dataset_qa=dataset_id, analisis_qa=analisis_id)

    # JWT de acceso creado exclusivamente en la replica, con SECRET_KEY efimera.
    # La cadena del token se usa solo en RAM y nunca se registra.
    token = AccessToken.for_user(user)
    path = f"/api/v1/datasets-analisis/{dataset_id}/"

    code, _, _, sec = get(path)
    registrar(paso="dataset_anonimo", resultado="OK" if code == 401 else "ERROR", http=code, segundos=sec)
    if code != 401:
        return 16

    code, _, _, sec = get(path, token)
    registrar(paso="dataset_propietario", resultado="OK" if code == 200 else "ERROR", http=code, segundos=sec)
    if code != 200:
        return 17

    code, ct, body, sec = get(path + "reporte/pdf/", token)
    is_pdf = code == 200 and ct.lower().startswith("application/pdf") and body.startswith(b"%PDF-")
    registrar(
        paso="reporte_pdf_recuperado", resultado="OK" if is_pdf else "ERROR",
        http=code, mime=ct.split(";")[0], bytes=len(body), firma_pdf=is_pdf, segundos=sec,
    )
    if not is_pdf:
        return 18

    archivo = analisis.ruta_imagen_original
    if not archivo or not archivo.name:
        registrar(paso="media_original", resultado="ERROR", razon="sin ruta en la copia de DB")
        return 19
    try:
        with archivo.open("rb") as handle:
            disk_hash = hashlib.sha256(handle.read()).hexdigest()
    except (OSError, ValueError):
        registrar(paso="media_original", resultado="ERROR", razon="no disponible en copia multimedia")
        return 20

    code, _, body, sec = get(f"/api/v1/private-media/analisis/{analisis_id}/original/", token)
    same = code == 200 and len(body) > 0 and hashlib.sha256(body).hexdigest() == disk_hash
    registrar(
        paso="media_privada_nginx_xaccel", resultado="OK" if same else "ERROR",
        http=code, bytes=len(body), sha256_iguales=same, segundos=sec,
    )
    if not same:
        return 21

    code, _, _, sec = get(f"/api/v1/private-media/analisis/{analisis_id}/original/")
    registrar(paso="media_anonima", resultado="OK" if code == 401 else "ERROR", http=code, segundos=sec)
    if code != 401:
        return 22

    registrar(
        paso="resultado_global", resultado="APROBADO",
        alcance="PostgreSQL + Django + Redis + Nginx + PDF + multimedia recuperada; sin Celery, YOLO ni failover",
    )
    return 0


if __name__ == "__main__":
    try:
        if os.environ.get("CP25_TEST_RENDIMIENTO") == "1":
            sys.exit(carga_aislada())
        sys.exit(main())
    except Exception as exc:
        registrar(paso="excepcion", resultado="ERROR", tipo=type(exc).__name__)
        sys.exit(30)
