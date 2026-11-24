"""Benchmark local y aislado de derivados de micrografías sintéticas.

Desde la raíz: python scripts/benchmark_media_derivada.py --count 20
Usa exclusivamente SQLite en memoria, media temporal y el servicio real de
generación. No ejecuta YOLO, no contacta Redis/Nginx ni accede a media real.
El escenario de 100 análisis es extrapolado linealmente, no medido.
"""

import argparse
import os
import statistics
import sys
import tempfile
from datetime import date
from pathlib import Path
from time import perf_counter

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DJANGO_SETTINGS_MODULE"] = "core.test_settings"


def crear_fuentes(raiz, indice, ancho, alto):
    """Textura, iluminación, partículas y marcas generadas desde una semilla."""
    rng = np.random.default_rng(20261124 + indice)
    x = np.linspace(-1, 1, ancho, dtype=np.float32)
    y = np.linspace(-1, 1, alto, dtype=np.float32)
    fondo = 195 - 35 * (x[None, :] ** 2 + y[:, None] ** 2)
    ruido = rng.normal(0, 9, (alto, ancho)).astype(np.float32)
    gris = np.clip(fondo + ruido, 0, 255).astype(np.uint8)
    rgb = np.stack((gris, np.clip(gris.astype(np.int16) + 7, 0, 255),
                    np.clip(gris.astype(np.int16) - 9, 0, 255)), axis=-1).astype(np.uint8)
    with Image.fromarray(rgb) as imagen:
        draw = ImageDraw.Draw(imagen)
        cajas = []
        for _ in range(45):
            px, py = int(rng.integers(0, ancho - 80)), int(rng.integers(0, alto - 80))
            dx, dy = int(rng.integers(10, 80)), int(rng.integers(5, 80))
            caja = (px, py, px + dx, py + dy)
            color = tuple(int(c) for c in rng.integers(30, 160, 3))
            if rng.random() < 0.5:
                draw.line((px, py, px + dx, py + dy), fill=color, width=4)
            else:
                draw.ellipse(caja, fill=color)
            cajas.append(caja)
        original = f"analisis/originales/sintetica-{indice}.png"
        anotada = f"analisis/segmentadas/sintetica-{indice}.jpg"
        for nombre in (original, anotada):
            (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
        imagen.save(raiz / original)
        for caja in cajas:
            draw.rectangle(caja, outline=(0, 230, 80), width=2)
        imagen.save(raiz / anotada, quality=90)
    return original, anotada


def ms(segundos):
    return segundos * 1000


def resumen(registros, n, factor=1, etiqueta="MEDIDO"):
    datos = registros[:n]
    print(f"\n=== {n * factor} análisis ({etiqueta}; {2 * n * factor} fuentes, {4 * n * factor} WebP) ===")
    for tipo in ("original", "anotada"):
        filas = [fila[tipo] for fila in datos]
        print(f"{tipo}:")
        print("  formato                 media bytes    total bytes    lectura caliente total ms")
        for variante in ("fuente", "thumb", "preview"):
            sizes = [fila[variante]["bytes"] for fila in filas]
            lecturas = [fila[variante]["read_s"] for fila in filas]
            print(f"  {variante:20s} {statistics.mean(sizes):12.0f} {sum(sizes)*factor:14,d} {ms(sum(lecturas)*factor):20.2f}")
        gen = [fila["generation_s"] for fila in filas]
        print(f"  generación fría ambos WebP: media {ms(statistics.mean(gen)):.2f} ms, total {sum(gen)*factor:.3f} s")
    total_gen = sum(fila[t]["generation_s"] for fila in datos for t in ("original", "anotada"))
    total_read = sum(fila[t][v]["read_s"] for fila in datos for t in ("original", "anotada") for v in ("thumb", "preview"))
    total_sources = sum(fila[t]["fuente"]["bytes"] for fila in datos for t in ("original", "anotada"))
    total_derivatives = sum(fila[t][v]["bytes"] for fila in datos for t in ("original", "anotada") for v in ("thumb", "preview"))
    print(f"Total generación fría: {total_gen*factor:.3f} s")
    print(f"Total lectura caliente 4 WebP/análisis: {ms(total_read*factor):.2f} ms")
    print(f"Total bytes fuentes: {total_sources*factor:,d}")
    print(f"Total bytes derivados: {total_derivatives*factor:,d} ({100*total_derivatives/total_sources:.2f}% del peso de las fuentes)")
    for variante in ("thumb", "preview"):
        fuente_bytes = sum(fila[t]["fuente"]["bytes"] for fila in datos for t in ("original", "anotada"))
        derivado_bytes = sum(fila[t][variante]["bytes"] for fila in datos for t in ("original", "anotada"))
        print(f"Reducción {variante} vs fuentes correspondientes: {100*(1-derivado_bytes/fuente_bytes):.2f}%")


def ejecutar(count, ancho, alto):
    import django
    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.test import override_settings
    from apps.api.models import Analisis, Muestra, Usuario
    from apps.api.services.media_derivados import fuente, generar_derivados, obtener_derivado

    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
    assert settings.DATABASES["default"]["NAME"] == ":memory:"
    registros = []
    with tempfile.TemporaryDirectory(prefix="benchmark-media-sintetica-") as tmp:
        raiz = Path(tmp)
        with override_settings(MEDIA_ROOT=tmp):
            call_command("migrate", verbosity=0, interactive=False)
            usuario = Usuario.objects.create_user("sintetico", "sintetico@example.invalid", "Benchmark!")
            muestra = Muestra.objects.create(
                fk_usuario=usuario, codigo="BENCH-SINTETICO", punto_monitoreo="Ficticio",
                fecha_colecta=date(2026, 11, 24),
            )
            print(f"Sintéticas: {count} análisis, {ancho}x{alto} px, PNG original / JPEG anotada.")
            print("Generación fría = ausencia de WebP; lectura caliente = búsqueda y lectura local de bytes tras generar.")
            print("Excluye creación de fuentes, migraciones, Celery, HTTP, Nginx y transferencia de red.", flush=True)
            for indice in range(count):
                original, anotada = crear_fuentes(raiz, indice, ancho, alto)
                analisis = Analisis.objects.create(
                    fk_muestra=muestra, fk_usuario=usuario, modelo_version="benchmark",
                    canal_led="BLANCO", estado="COMPLETADO",
                    ruta_imagen_original=original, ruta_imagen_segmentada=anotada,
                )
                registro = {}
                for tipo in ("original", "anotada"):
                    ruta, huella = fuente(analisis, tipo)
                    assert obtener_derivado(analisis.pk, tipo, huella, "thumb") is None
                    inicio = perf_counter()
                    assert generar_derivados(analisis.pk, tipo, huella)
                    gen = perf_counter() - inicio
                    fila = {"generation_s": gen}
                    inicio = perf_counter()
                    contenido = ruta.read_bytes()
                    fila["fuente"] = {"bytes": len(contenido), "read_s": perf_counter() - inicio}
                    for variante in ("thumb", "preview"):
                        inicio = perf_counter()
                        resultado = obtener_derivado(analisis.pk, tipo, huella, variante)
                        assert resultado is not None and resultado[2:] == (ancho, alto)
                        contenido = resultado[0].read_bytes()
                        fila[variante] = {"bytes": len(contenido), "read_s": perf_counter() - inicio}
                    registro[tipo] = fila
                registros.append(registro)
                if indice == 0 or (indice + 1) % 5 == 0:
                    print(f"Medidos {indice + 1}/{count} análisis", flush=True)
            resumen(registros, 1)
            if count > 1:
                resumen(registros, count)
            if count < 100 and 100 % count == 0:
                resumen(registros, count, factor=100 // count, etiqueta="EXTRAPOLADO LINEALMENTE")
    print("\nMedia temporal eliminada; ninguna fuente real utilizada.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=20, choices=(1, 5, 10, 20, 100))
    parser.add_argument("--width", type=int, default=2400)
    parser.add_argument("--height", type=int, default=1600)
    args = parser.parse_args()
    if min(args.width, args.height) < 100 or args.width * args.height > 12_000_000:
        parser.error("Dimensiones sintéticas entre 100 px/lado y 12 MP en total.")
    ejecutar(args.count, args.width, args.height)
