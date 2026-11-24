"""Prepara lotes históricos fuera de las peticiones interactivas."""

from django.core.management.base import BaseCommand, CommandError
from django.http import Http404

from ...models import Analisis
from ...services.media_derivados import TAMANOS, fuente, generar_derivados, obtener_derivado


class Command(BaseCommand):
    help = "Genera WebP privados de análisis completados (máximo 100 análisis por ejecución)."

    def add_arguments(self, parser):
        parser.add_argument("--dataset-id", type=int, required=True)
        parser.add_argument("--after-id", type=int, default=0)
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        dataset_id = options["dataset_id"]
        after_id = options["after_id"]
        limite = options["limit"]
        if dataset_id <= 0 or after_id < 0 or not 1 <= limite <= 100:
            raise CommandError("dataset-id positivo, after-id no negativo y limit entre 1 y 100.")
        registros = list(
            Analisis.objects.filter(fk_dataset_id=dataset_id, estado="COMPLETADO", pk__gt=after_id)
            .order_by("pk")[:limite]
        )
        pendientes = generadas = existentes = fallidas = 0
        for analisis in registros:
            for tipo in ("original", "anotada"):
                try:
                    _, huella = fuente(analisis, tipo)
                except Http404:
                    continue
                if all(obtener_derivado(analisis.pk, tipo, huella, variante) for variante in TAMANOS):
                    existentes += 1
                    continue
                pendientes += 1
                if not options["dry_run"]:
                    if generar_derivados(analisis.pk, tipo, huella):
                        generadas += 1
                    else:
                        fallidas += 1
        ultimo = registros[-1].pk if registros else after_id
        self.stdout.write(
            f"Análisis={len(registros)} existentes={existentes} pendientes={pendientes} "
            f"generadas={generadas} fallidas={fallidas} after-id={ultimo} dry-run={options['dry_run']}"
        )
        if fallidas:
            raise CommandError("Hubo fuentes sin derivados. Revise los registros del comando.")
