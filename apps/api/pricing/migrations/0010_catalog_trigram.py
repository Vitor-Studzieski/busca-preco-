from django.db import migrations


def create_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        schema_editor.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
        schema_editor.execute(
            "CREATE INDEX IF NOT EXISTS pricing_catalog_name_trgm "
            "ON pricing_catalogitem USING gin (name_normalized gin_trgm_ops)"
        )


def drop_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP INDEX IF EXISTS pricing_catalog_name_trgm")


class Migration(migrations.Migration):
    dependencies = [("pricing", "0009_hostratelimit_last_http_hostratelimit_paused_until_and_more")]
    operations = [migrations.RunPython(create_index, drop_index)]
