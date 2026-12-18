from django.core.management.base import BaseCommand
from django.db import transaction

from pricing.models import Mapping, ProductEAN
from pricing.normalization import normalize_gtin


class Command(BaseCommand):
    help = "Propaga GTINs de vínculos confirmados com origem registrada."

    def add_arguments(self, parser):
        parser.add_argument("--gravar", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        added = conflicts = 0
        for mapping in (
            Mapping.objects.filter(status=Mapping.Status.CONFIRMED)
            .exclude(external_gtin="")
            .iterator()
        ):
            gtin = normalize_gtin(mapping.external_gtin)
            if not gtin:
                continue
            owner = ProductEAN.objects.filter(gtin14=gtin).first()
            if owner:
                conflicts += int(owner.product_id != mapping.product_id)
            elif options["gravar"]:
                ProductEAN.objects.get_or_create(
                    gtin14=gtin,
                    defaults={
                        "product_id": mapping.product_id,
                        "source": mapping.retailer.connector_key + "_catalogo",
                    },
                )
                added += 1
            else:
                added += 1
        self.stdout.write(
            f"GTINs novos: {added}; conflitos: {conflicts}; gravar: {options['gravar']}."
        )
