from django.core.management.base import BaseCommand

from pricing.catalog_engine import normalize_name
from pricing.catalog_service import enrich_reference
from pricing.models import Mapping, MasterProduct


class Command(BaseCommand):
    help = "Extrai medidas e tokens do cadastro e GTIN de vínculos confirmados da Pompéia."

    def handle(self, *args, **options):
        missing = []
        for product in MasterProduct.objects.filter(active=True).iterator():
            normalized = normalize_name(product.description, product.brand)
            if not product.brand:
                reference = Mapping.objects.filter(
                    product=product, retailer__slug="pompeia-l02", status=Mapping.Status.CONFIRMED
                ).first()
                if reference:
                    brand = normalize_name(reference.catalog_name, reference.catalog_brand).brand
                    if brand:
                        product.brand = brand
                        product.brand_source = "pompeia_catalogo"
            if normalized.measure_value is None:
                missing.append(product.erp_code)
            else:
                product.measure_amount = normalized.measure_value
                product.measure_unit = normalized.measure_unit
                product.units_per_pack = normalized.pack_quantity
            product.protected_tokens = list(normalized.protected_tokens)
            formats = sorted(
                set(normalized.tokens)
                & {"pet", "vidro", "lata", "sache", "caixa", "pacote", "garrafa"}
            )
            if not product.packaging and len(formats) == 1:
                product.packaging = formats[0]
            variants = sorted(set(normalized.protected_tokens) - set(formats) - {"sem"})
            if not product.variants:
                product.variants = variants
            if not product.variant and variants:
                product.variant = ", ".join(variants)[:120]
            if not product.family and product.category:
                product.family = product.category
            product.save(
                update_fields=[
                    "measure_amount",
                    "measure_unit",
                    "units_per_pack",
                    "protected_tokens",
                    "brand",
                    "brand_source",
                    "packaging",
                    "variants",
                    "variant",
                    "family",
                    "normalized_description",
                    "updated_at",
                ]
            )
        for mapping in Mapping.objects.filter(
            retailer__slug="pompeia-l02", status=Mapping.Status.CONFIRMED
        ).select_related("product", "retailer"):
            enrich_reference(mapping)
        self.stdout.write(f"Produtos sem medida ({len(missing)}): {', '.join(missing)}")
