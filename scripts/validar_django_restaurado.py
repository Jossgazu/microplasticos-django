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
from queue import Empty, Queue
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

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


def carga_sostenida_30vu():
    """30 VU/600 s de lectura en una red aislada, nunca contra producción.

    El runner fija el máximo de 30 VU, 1 segundo de pausa por VU, timeout de
    8 segundos, detención ante 5xx/timeout y emite evidencia cada 60 segundos.
    Es una prueba de HTTP/datasets QA; no mide inferencia YOLO.
    """
    uid = int(os.environ.get("CP25_QA_USER_ID", "14"))
    did = int(os.environ.get("CP25_QA_DATASET_ID", "807"))
    usuario = Usuario.objects.filter(pk=uid, activo=True).first()
    if usuario is None or not Dataset.objects.filter(pk=did, fk_usuario_id=uid).exists():
        print('CP19_10M_JSON={"estado":"NO_APLICABLE","motivo":"sin_dataset_QA"}', flush=True)
        return 41
    jwt = AccessToken.for_user(usuario)
    if os.environ.get("CP25_ENTORNO_AISLADO") != "1":
        print('CP19_10M_JSON={"estado":"CANCELADO","motivo":"no_se_acredito_red_interna"}', flush=True)
        return 42

    vus = 30
    duracion = 600
    inicio = time.monotonic()
    limite = inicio + duracion
    deten = Event()
    cola = Queue()
    ruta = f"/api/v1/datasets-analisis/{did}/"

    def vuelta(vu):
        n = 0
        while not deten.is_set() and time.monotonic() < limite:
            dataset = (vu + n) % 2 == 0
            try:
                codigo, _, _, segundos = get(
                    ruta if dataset else "/healthz/",
                    jwt if dataset else None,
                    timeout=8,
                )
            except (OSError, TimeoutError, ValueError):
                codigo, segundos = 0, 8.0
            cola.put((codigo, segundos, dataset))
            if codigo == 0 or codigo >= 500:
                deten.set()
                break
            n += 1
            if not deten.is_set():
                time.sleep(min(1.0, max(0.0, limite - time.monotonic())))

    todo = []
    with ThreadPoolExecutor(max_workers=vus) as grupo:
        pendientes = [grupo.submit(vuelta, n) for n in range(vus)]
        minuto = 0
        while True:
            ahora = time.monotonic()
            siguiente = inicio + (minuto + 1) * 60
            while ahora < min(siguiente, limite) and not deten.is_set():
                time.sleep(min(2, min(siguiente, limite) - ahora))
                ahora = time.monotonic()
            while True:
                try:
                    todo.append(cola.get_nowait())
                except Empty:
                    break
            minuto += 1
            resumen = {
                "minuto": minuto,
                "transcurrido_s": round(time.monotonic() - inicio, 2),
                "vus_objetivo": vus,
                "peticiones_acumuladas": len(todo),
                "errores_acumulados": sum(1 for fila in todo if fila[0] != 200),
                "p95_acumulado_ms": _percentil([fila[1] for fila in todo], 95),
                "corte_seguridad": deten.is_set(),
            }
            print("CP19_MINUTO_JSON=" + json.dumps(resumen, sort_keys=True), flush=True)
            if deten.is_set() or time.monotonic() >= limite:
                break
        for pendiente in pendientes:
            pendiente.result()
    while True:
        try:
            todo.append(cola.get_nowait())
        except Empty:
            break
    transcurrido = time.monotonic() - inicio
    errados = [fila for fila in todo if fila[0] != 200]
    duracion_valida = transcurrido >= duracion and not deten.is_set()
    salida = {
        "perfil": "load_30vu_10min",
        "entorno": "replica_Docker_aislada",
        "vus": vus, "duracion_objetivo_s": duracion,
        "duracion_real_s": round(transcurrido, 2),
        "solicitudes": len(todo),
        "http_200": len(todo) - len(errados),
        "errores": len(errados),
        "errores_5xx": sum(1 for x in todo if x[0] >= 500),
        "timeouts": sum(1 for x in todo if x[0] == 0),
        "dataset_qa": sum(1 for x in todo if x[2]),
        "healthz": sum(1 for x in todo if not x[2]),
        "rps": round(len(todo) / max(transcurrido, 0.001), 2),
        "p50_ms": _percentil([x[1] for x in todo], 50),
        "p95_ms": _percentil([x[1] for x in todo], 95),
        "p99_ms": _percentil([x[1] for x in todo], 99),
        "cumple_p95_2000ms": bool(todo) and _percentil([x[1] for x in todo], 95) < 2000,
        "completo": duracion_valida and len(todo) > 0 and not errados,
        "sin_yolo": True, "sin_fallar_produccion": True,
    }
    salida["cumple_rnf03_en_alcance"] = salida["completo"] and salida["cumple_p95_2000ms"]
    print("CP19_10M_JSON=" + json.dumps(salida, sort_keys=True), flush=True)
    return 0 if salida["cumple_rnf03_en_alcance"] else 43


def recuperar_cola_celery():
    """Prueba de AOF/worker SOLO contra PostgreSQL/Redis clonados.

    preparar: crea EN_COLA para usuario/dataset QA de la copia y envía trabajo
    mientras el worker temporal está detenido.
    verificar: tras reiniciar Redis y arrancar el worker temporal, espera YOLO
    y comprueba idempotencia de una reentrega controlada.
    """
    from apps.api.tasks import procesar_imagen

    if (
        os.environ.get("CP25_ENTORNO_AISLADO") != "1"
        or os.environ.get("DATABASE_HOST") != "database"
        or os.environ.get("CELERY_BROKER_URL") != "redis://redis:6379/0"
    ):
        print('CP25_COLA_JSON={"estado":"ABORTADO","motivo":"no_se_acredito_aislamiento"}', flush=True)
        return 51
    fase = os.environ.get("CP25_RECOVERY_PHASE")
    uid = int(os.environ.get("CP25_QA_USER_ID", "14"))
    did = int(os.environ.get("CP25_QA_DATASET_ID", "807"))
    aid = int(os.environ.get("CP25_QA_ANALISIS_ID", "192"))
    fuente = Analisis.objects.filter(
        pk=aid, fk_usuario_id=uid, fk_dataset_id=did,
        estado="COMPLETADO",
    ).first()
    if not fuente or not fuente.ruta_imagen_original or not fuente.ruta_imagen_original.storage.exists(fuente.ruta_imagen_original.name):
        print('CP25_COLA_JSON={"estado":"NO_APLICABLE","motivo":"falta_imagen_QA_restaurada"}', flush=True)
        return 52
    if fase == "preparar":
        tarea = str(uuid4())
        qa = Analisis.objects.create(
            fk_usuario=fuente.fk_usuario,
            fk_muestra=fuente.fk_muestra,
            fk_dataset=fuente.fk_dataset,
            modelo_version="CP25-cola-aislada",
            canal_led=fuente.canal_led,
            ruta_imagen_original=fuente.ruta_imagen_original.name,
            id_tarea=tarea,
            estado="EN_COLA",
        )
        try:
            procesar_imagen.apply_async(args=[qa.pk], task_id=tarea, queue="analisis")
        except Exception as exc:
            qa.delete()
            print("CP25_COLA_JSON=" + json.dumps({
                "paso": "encolar", "estado": "ERROR", "error": type(exc).__name__,
            }), flush=True)
            return 53
        print("CP25_COLA_JSON=" + json.dumps({
            "paso": "preparar",
            "estado": "EN_COLA",
            "id_analisis_qa_nuevo": qa.pk,
            "id_usuario_qa": uid,
            "id_dataset_qa": did,
            "imagen": "reutilizada_desde_backup_sin_escribir_original",
            "sin_worker": True,
        }, sort_keys=True), flush=True)
        return 0
    if fase == "verificar":
        qa_id = int(os.environ.get("CP25_RECOVERY_ANALYSIS_ID", "0"))
        if qa_id <= 0:
            return 54
        qa = Analisis.objects.filter(
            pk=qa_id, fk_usuario_id=uid, fk_dataset_id=did,
            ruta_imagen_original=fuente.ruta_imagen_original.name,
        ).first()
        if not qa or qa.pk == fuente.pk:
            print('CP25_COLA_JSON={"estado":"ERROR","motivo":"analisis_QA_no_identificado"}', flush=True)
            return 55
        inicio = time.monotonic()
        maximo = 240
        while time.monotonic() - inicio < maximo:
            qa.refresh_from_db()
            if qa.estado in {"COMPLETADO", "ERROR"}:
                break
            time.sleep(2)
        transcurrido = round(time.monotonic() - inicio, 2)
        anotada = bool(qa.ruta_imagen_segmentada and qa.ruta_imagen_segmentada.storage.exists(qa.ruta_imagen_segmentada.name))
        particulas = qa.particulas.count()
        valido = qa.estado == "COMPLETADO" and anotada and qa.fecha_inicio_procesamiento is not None
        salida = {
            "paso": "verificar",
            "estado": qa.estado, "id_analisis_qa_nuevo": qa.pk,
            "segundos_espera_worker": transcurrido,
            "estado_completado": valido,
            "imagen_anotada_disponible": anotada,
            "particulas": particulas,
            "tiempo_inferencia_registrado_s": float(qa.tiempo_procesamiento_s or 0),
        }
        if not valido:
            salida["resultado"] = "ERROR_O_TIMEOUT"
            print("CP25_COLA_JSON=" + json.dumps(salida, sort_keys=True), flush=True)
            return 56
        # Reentregar la tarea completada al mismo worker no debe regenerar
        # archivos ni añadir partículas duplicadas.
        nuevo = procesar_imagen.apply_async(args=[qa.pk], queue="analisis")
        nuevo.get(timeout=45)
        qa.refresh_from_db()
        salida["idempotencia_sin_duplicados"] = (
            qa.estado == "COMPLETADO" and qa.particulas.count() == particulas
        )
        salida["resultado"] = "APROBADO" if salida["idempotencia_sin_duplicados"] else "ERROR"
        print("CP25_COLA_JSON=" + json.dumps(salida, sort_keys=True), flush=True)
        return 0 if salida["idempotencia_sin_duplicados"] else 57
    return 58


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
        if os.environ.get("CP25_RECOVERY_PHASE") in {"preparar", "verificar"}:
            sys.exit(recuperar_cola_celery())
        if os.environ.get("CP25_TEST_CARGA_SOSTENIDA") == "1":
            sys.exit(carga_sostenida_30vu())
        if os.environ.get("CP25_TEST_RENDIMIENTO") == "1":
            sys.exit(carga_aislada())
        sys.exit(main())
    except Exception as exc:
        registrar(paso="excepcion", resultado="ERROR", tipo=type(exc).__name__)
        sys.exit(30)
