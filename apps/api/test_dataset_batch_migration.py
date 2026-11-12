"""Pruebas del backfill histórico DATASETM -> MUESTRA -> ANALISIS (SQLite)."""

from datetime import date
from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase

from .models import Analisis, Dataset, Entrenamiento, Imagen, Muestra, Rol, Usuario

backfill = import_module(
    "apps.api.migrations.0012_dataset_batch_links"
).crear_lotes_historicos


class DatasetBatchMigrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        rol = Rol.objects.create(nombre="INVESTIGADOR")
        cls.usuario = Usuario.objects.create_user(
            username="historial-dataset", email="historial@example.com",
            nombres="Histórico", apellidos="Investigador",
            password="prueba", fk_rol=rol,
        )

    def muestra(self, codigo):
        return Muestra.objects.create(
            fk_usuario=self.usuario,
            codigo=codigo,
            punto_monitoreo="Arequipa",
            fecha_colecta=date(2026, 11, 11),
        )

    def analisis(self, muestra, indice, *, fk_dataset=None):
        return Analisis.objects.create(
            fk_muestra=muestra,
            fk_usuario=self.usuario,
            fk_dataset=fk_dataset,
            modelo_version="yolo-qa",
            canal_led="BLANCO",
            ruta_imagen_original=f"analisis/originales/historico-{indice}.png",
        )

    def ejecutar_backfill(self):
        # Usa los modelos actuales en el mismo contrato ORM que los modelos
        # históricos de RunPython; sin editar o reejecutar migraciones físicas.
        backfill(apps, SimpleNamespace(connection=connection))

    def test_rellena_una_fila_por_muestra_con_sus_analisis_y_conserva_vacias(self):
        primera = self.muestra("MOQ-HIST-01")
        segunda = self.muestra("MOQ-HIST-02")
        sin_imagenes = self.muestra("MOQ-HIST-03")
        a1 = self.analisis(primera, 1)
        a2 = self.analisis(primera, 2)
        a3 = self.analisis(segunda, 3)

        self.assertFalse(Dataset.objects.exists())
        self.ejecutar_backfill()

        self.assertEqual(Dataset.objects.count(), 3)
        for muestra, esperado in ((primera, 2), (segunda, 1), (sin_imagenes, 0)):
            lote = Dataset.objects.get(fk_muestra=muestra)
            self.assertEqual(lote.fk_usuario_id, self.usuario.pk)
            self.assertEqual(lote.nombre, f"Histórico · {muestra.codigo}")
            self.assertEqual(lote.version, f"hist-{muestra.pk}")
            self.assertEqual(lote.total_imagenes, esperado)
            self.assertLessEqual(len(lote.nombre), 80)
            self.assertLessEqual(len(lote.version), 20)

        self.assertEqual(
            list(Analisis.objects.filter(pk__in=[a1.pk, a2.pk]).values_list("fk_dataset_id", flat=True)),
            [Dataset.objects.get(fk_muestra=primera).pk] * 2,
        )
        self.assertEqual(
            Analisis.objects.get(pk=a3.pk).fk_dataset_id,
            Dataset.objects.get(fk_muestra=segunda).pk,
        )
        # Reejecutable: no se crean nuevos lotes y se conserva cada FK.
        original = list(Dataset.objects.order_by("pk").values_list("pk", flat=True))
        self.ejecutar_backfill()
        self.assertEqual(
            list(Dataset.objects.order_by("pk").values_list("pk", flat=True)),
            original,
        )

        # Ejecutar una vez más tras una escritura legacy asocia el nuevo
        # análisis no enlazado sin crear otro dataset.
        tardio = self.analisis(primera, 4)
        self.ejecutar_backfill()
        self.assertEqual(Dataset.objects.count(), 3)
        self.assertEqual(
            Analisis.objects.get(pk=tardio.pk).fk_dataset_id,
            Dataset.objects.get(fk_muestra=primera).pk,
        )
        self.assertEqual(Dataset.objects.get(fk_muestra=primera).total_imagenes, 3)

    def test_colision_nombre_version_no_reutiliza_dataset_legacy_ni_borra_relaciones(self):
        muestra = self.muestra("MOQ-COLISION")
        version_esperada = f"hist-{muestra.pk}"
        legacy = Dataset.objects.create(
            fk_usuario=self.usuario,
            nombre=f"Histórico · {muestra.codigo}",
            version=version_esperada,
            total_imagenes=7,
        )
        imagen_legacy = Imagen.objects.create(
            fk_dataset=legacy,
            ruta_archivo="datasets/archivos/legacy.png",
            hash_sha256="a" * 64,
            etiqueta_n1="PLASTICO",
            etiqueta_n3="AZUL",
            etiqueta_n4="FIBRA",
            fuente="LABORATORIO",
        )
        entrenamiento_legacy = Entrenamiento.objects.create(
            fk_dataset=legacy,
            fk_usuario=self.usuario,
            version="legacy-model-v1",
        )
        analisis = self.analisis(muestra, 51)

        self.ejecutar_backfill()
        legacy.refresh_from_db()
        nuevo = Dataset.objects.get(fk_muestra=muestra)
        self.assertNotEqual(nuevo.pk, legacy.pk)
        self.assertEqual(nuevo.version, f"{version_esperada}-1")
        self.assertEqual(nuevo.nombre, legacy.nombre)
        self.assertEqual(nuevo.total_imagenes, 1)
        self.assertEqual(legacy.total_imagenes, 7)
        self.assertIsNone(legacy.fk_muestra_id)
        self.assertEqual(Imagen.objects.get(pk=imagen_legacy.pk).fk_dataset_id, legacy.pk)
        self.assertEqual(Entrenamiento.objects.get(pk=entrenamiento_legacy.pk).fk_dataset_id, legacy.pk)
        self.assertEqual(Analisis.objects.get(pk=analisis.pk).fk_dataset_id, nuevo.pk)
        self.ejecutar_backfill()
        self.assertEqual(Dataset.objects.count(), 2)

    def test_conserva_fks_confirmados_y_protege_el_borrado_de_muestra_y_lote(self):
        muestra = self.muestra("MOQ-CONFIRMADO")
        existente = Dataset.objects.create(
            fk_muestra=muestra, fk_usuario=self.usuario,
            nombre="Carga inicial", version="lote-123",
        )
        analisis = self.analisis(muestra, 61, fk_dataset=existente)
        self.analisis(muestra, 62)

        self.ejecutar_backfill()
        self.assertEqual(Dataset.objects.filter(fk_muestra=muestra).count(), 1)
        self.assertEqual(Analisis.objects.filter(fk_dataset=existente).count(), 2)
        self.assertEqual(Dataset.objects.get(pk=existente.pk).version, "lote-123")
        self.assertEqual(Analisis.objects.get(pk=analisis.pk).fk_dataset_id, existente.pk)
        with self.assertRaises(ProtectedError):
            existente.delete()
        with self.assertRaises(ProtectedError):
            muestra.delete()


class DatasetBatchSchemaMigrationTests(TransactionTestCase):
    """Ejecuta 0011 -> 0012 (DDL) -> 0013 (datos) con filas legacy."""

    def test_aplicar_migraciones_separadas_sobre_tablas_legacy_preserva_filas(self):
        anterior = ("api", "0011_particula_segmentacion_color")
        intermedia = ("api", "0012_dataset_batch_links")
        posterior = ("api", "0013_backfill_dataset_batches")
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([anterior])
            modelos_anteriores = executor.loader.project_state([anterior]).apps
            OldRol = modelos_anteriores.get_model("api", "Rol")
            OldUsuario = modelos_anteriores.get_model("api", "Usuario")
            OldMuestra = modelos_anteriores.get_model("api", "Muestra")
            OldAnalisis = modelos_anteriores.get_model("api", "Analisis")
            OldDataset = modelos_anteriores.get_model("api", "Dataset")

            rol = OldRol.objects.create(nombre="INVESTIGADOR")
            usuario = OldUsuario.objects.create(
                fk_rol_id=rol.pk,
                username="usuario-previo",
                email="previo@example.com",
                password="hash-previo",
                nombres="Antes",
                apellidos="Migración",
            )
            muestra = OldMuestra.objects.create(
                fk_usuario_id=usuario.pk,
                codigo="ANTES-001",
                punto_monitoreo="Moquegua",
                fecha_colecta=date(2026, 11, 10),
            )
            vieja = OldDataset.objects.create(
                fk_usuario_id=usuario.pk, nombre="Entrenamiento anterior",
                version="legacy-v1", total_imagenes=8,
            )
            ids_analisis = [
                OldAnalisis.objects.create(
                    fk_muestra_id=muestra.pk, fk_usuario_id=usuario.pk,
                    modelo_version="yolo-qa", canal_led="BLANCO",
                    ruta_imagen_original=f"analisis/originales/{indice}.png",
                ).pk
                for indice in range(2)
            ]

            # Las FKs e índices deben crearse y confirmar su transacción en
            # 0012 ANTES del INSERT/UPDATE del backfill de 0013 (PostgreSQL).
            executor = MigrationExecutor(connection)
            executor.migrate([intermedia])
            modelos_intermedios = executor.loader.project_state([intermedia]).apps
            DatasetIntermedio = modelos_intermedios.get_model("api", "Dataset")
            AnalisisIntermedio = modelos_intermedios.get_model("api", "Analisis")
            self.assertFalse(DatasetIntermedio.objects.filter(fk_muestra_id=muestra.pk).exists())
            self.assertEqual(
                AnalisisIntermedio.objects.filter(pk__in=ids_analisis, fk_dataset_id__isnull=True).count(),
                len(ids_analisis),
            )

            executor = MigrationExecutor(connection)
            executor.migrate([posterior])
            modelos_nuevos = executor.loader.project_state([posterior]).apps
            NewDataset = modelos_nuevos.get_model("api", "Dataset")
            NewAnalisis = modelos_nuevos.get_model("api", "Analisis")
            NewMuestra = modelos_nuevos.get_model("api", "Muestra")

            lote = NewDataset.objects.get(fk_muestra_id=muestra.pk)
            self.assertEqual(lote.nombre, "Histórico · ANTES-001")
            self.assertEqual(lote.version, f"hist-{muestra.pk}")
            self.assertEqual(lote.fk_usuario_id, usuario.pk)
            self.assertEqual(lote.total_imagenes, 2)
            self.assertEqual(
                set(NewAnalisis.objects.filter(fk_dataset_id=lote.pk).values_list("pk", flat=True)),
                set(ids_analisis),
            )
            self.assertEqual(NewMuestra.objects.count(), 1)
            self.assertEqual(NewDataset.objects.count(), 2)
            self.assertEqual(NewDataset.objects.get(pk=vieja.pk).version, "legacy-v1")
            self.assertIsNone(NewDataset.objects.get(pk=vieja.pk).fk_muestra_id)
        finally:
            # Dejar la DB de pruebas con las migraciones al día incluso si
            # falla una aserción y permitir ejecutar el resto de la suite.
            MigrationExecutor(connection).migrate([posterior])
