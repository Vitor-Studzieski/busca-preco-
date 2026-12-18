from django.db import migrations


def create_search_extensions_and_indexes(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        cursor.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS pricing_masterproduct_description_trgm "
            "ON pricing_masterproduct USING gin (normalized_description gin_trgm_ops)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS pricing_mappingcandidate_name_trgm "
            "ON pricing_mappingcandidate USING gin (name gin_trgm_ops)"
        )


class Migration(migrations.Migration):
    dependencies = [("pricing", "0001_initial")]

    operations = [
        migrations.RunPython(create_search_extensions_and_indexes, migrations.RunPython.noop)
    ]
