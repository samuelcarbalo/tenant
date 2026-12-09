"""
Repara el schema de bienes raíces en producción/test.

El listado GET /real-estate/offers/ hace SELECT de todas las columnas del
modelo. Si el código de 0006/0007 está desplegado pero faltan
latitude/longitude/images (o django_migrations las marcó aplicadas sin
crearlas), Postgres lanza ProgrammingError y la API responde 503.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder

REAL_ESTATE_MIGRATIONS = (
    "0002_realestateoffer_moderation_status",
    "0003_realestateoffer_image_url",
    "0004_alter_realestateoffer_image",
    "0005_realestateoffer_property_type_studio",
    "0006_realestateoffer_map_location",
    "0007_realestateoffer_images_gallery",
)

# Columnas que el catálogo público lee y que no están en 0001_initial.
REQUIRED_OFFER_COLUMNS = (
    "moderation_status",
    "image_url",
    "latitude",
    "longitude",
    "is_approximate_location",
    "privacy_radius_meters",
    "images",
)


class Command(BaseCommand):
    help = "Crea columnas de real_estate_offers si faltan (mapa, galería, moderación)."

    def handle(self, *args, **options):
        from real_estate.models import RealEstateOffer

        try:
            call_command("migrate", "real_estate", interactive=False, verbosity=1)
        except Exception as exc:  # noqa: BLE001
            self.stderr.write(self.style.WARNING(f"migrate real_estate inicial: {exc}"))

        self._ensure_offer_columns(RealEstateOffer)
        self._sync_migration_history(RealEstateOffer)

        try:
            call_command("migrate", "real_estate", interactive=False, verbosity=1)
        except Exception as exc:  # noqa: BLE001
            self.stderr.write(self.style.WARNING(f"migrate real_estate posterior: {exc}"))

        self._assert_schema(RealEstateOffer)
        self.stdout.write(self.style.SUCCESS("real_estate schema OK"))

    def _table_columns(self, table: str) -> set[str]:
        with connection.cursor() as cursor:
            try:
                description = connection.introspection.get_table_description(cursor, table)
            except Exception:
                return set()
        return {col.name for col in description}

    def _ensure_offer_columns(self, offer_model):
        table = offer_model._meta.db_table
        existing = self._table_columns(table)
        if not existing:
            self.stderr.write(
                self.style.WARNING(f"La tabla {table} no existe aún; se deja a migrate.")
            )
            return
        with connection.schema_editor() as editor:
            for name in REQUIRED_OFFER_COLUMNS:
                field = offer_model._meta.get_field(name)
                if field.column in existing:
                    continue
                editor.add_field(offer_model, field)
                existing.add(field.column)
                self.stdout.write(
                    self.style.SUCCESS(f"columna {table}.{field.column} creada")
                )

    def _sync_migration_history(self, offer_model):
        cols = self._table_columns(offer_model._meta.db_table)
        if not cols or not all(name in cols for name in REQUIRED_OFFER_COLUMNS):
            return
        recorder = MigrationRecorder(connection)
        applied = recorder.applied_migrations()
        for name in REAL_ESTATE_MIGRATIONS:
            if ("real_estate", name) not in applied:
                recorder.record_applied("real_estate", name)
                self.stdout.write(f"django_migrations: real_estate.{name} marcada como aplicada")

    def _assert_schema(self, offer_model):
        cols = self._table_columns(offer_model._meta.db_table)
        if not cols:
            raise SystemExit("ensure_real_estate_schema falló; no existe real_estate_offers")
        missing = [name for name in REQUIRED_OFFER_COLUMNS if name not in cols]
        if missing:
            raise SystemExit(f"ensure_real_estate_schema falló; siguen faltando: {missing}")
