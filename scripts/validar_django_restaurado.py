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


def get(ruta, token=None):
    headers = {"Host": "localhost", "Accept": "*/*", "User-Agent": "CP25-Restore-Offline/1.0"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = Request("http://nginx" + ruta, headers=headers, method="GET")
    comienzo = time.monotonic()
    try:
        with urlopen(req, timeout=45) as response:
            body = response.read(30_000_000)
            return response.status, response.headers.get("Content-Type", ""), body, round(time.monotonic() - comienzo, 3)
    except HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read(1024), round(time.monotonic() - comienzo, 3)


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
        sys.exit(main())
    except Exception as exc:
        registrar(paso="excepcion", resultado="ERROR", tipo=type(exc).__name__)
        sys.exit(30)
