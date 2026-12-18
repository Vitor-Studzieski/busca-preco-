from types import SimpleNamespace

from django.core.management.base import BaseCommand

from pricing.catalog_engine import index_candidate
from pricing.catalog_service import enrich_reference
from pricing.models import Mapping, MappingCandidate


class Command(BaseCommand):
    help = "Indexa vínculos e candidatos existentes sem alterar o histórico de preços."

    def handle(self, *args, **options):
        count = 0
        for mapping in (
            Mapping.objects.filter(status=Mapping.Status.CONFIRMED)
            .select_related("retailer", "product")
            .iterator()
        ):
            if not mapping.external_id:
                continue
            candidate = SimpleNamespace(
                external_id=mapping.external_id,
                external_sku=mapping.external_sku,
                external_gtin=mapping.external_gtin,
                name=mapping.catalog_name,
                brand=mapping.catalog_brand,
                measure=mapping.catalog_measure,
                product_url=mapping.product_url,
                observed_price=None,
                evidence={"source": "vinculo_existente"},
            )
            item = index_candidate(mapping.retailer, candidate, source="import")
            mapping.catalog_item = item
            mapping.save(update_fields=["catalog_item"])
            enrich_reference(mapping)
            count += 1
        for candidate in MappingCandidate.objects.select_related("retailer").iterator():
            if candidate.external_id and not candidate.dismissed:
                from pricing.models import CatalogItem

                if not CatalogItem.objects.filter(
                    retailer=candidate.retailer, external_id=candidate.external_id
                ).exists():
                    candidate.observed_price = None
                    index_candidate(candidate.retailer, candidate, source="import")
        self.stdout.write(f"{count} vínculos indexados.")
