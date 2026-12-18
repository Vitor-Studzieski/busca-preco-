import csv
from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pricing.models import ManualPrice, Mapping, PriceObservation, User
from pricing.serializers import ManualPriceSerializer
from pricing.views import _validate_manual_product_url


class Command(BaseCommand):
    help = "Importa preços manuais com autoria e preserva a coleta automática."

    def add_arguments(self, parser):
        parser.add_argument("arquivo")
        parser.add_argument("--autor", required=True)
        parser.add_argument("--gravar", action="store_true")

    def handle(self, *args, **options):
        try:
            author = User.objects.get(email=options["autor"])
            rows = []
            with Path(options["arquivo"]).open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    mapping = Mapping.objects.get(
                        product__erp_code=row["codigo_erp"], retailer__slug=row["mercado"]
                    )
                    date = datetime.fromisoformat(row["data"])
                    if timezone.is_naive(date):
                        raise ValueError("Data exige fuso.")
                    serializer = ManualPriceSerializer(
                        data={
                            "price": row["preco"],
                            "observed_at": date,
                            "product_url": row.get("url", ""),
                            "label_photo_url": row.get("foto_url", ""),
                        }
                    )
                    serializer.is_valid(raise_exception=True)
                    if row.get("url"):
                        _validate_manual_product_url(mapping.retailer, row["url"])
                    rows.append((mapping, serializer.validated_data))
            if not rows:
                raise ValueError("Arquivo vazio.")
        except Exception as error:
            raise CommandError(str(error)) from error
        if options["gravar"]:
            with transaction.atomic():
                for mapping, data in rows:
                    ManualPrice.objects.create(
                        mapping=mapping,
                        author=author,
                        price=data["price"],
                        observed_at=data["observed_at"],
                        product_url=data.get("product_url", ""),
                    )
                    PriceObservation.objects.create(
                        mapping=mapping,
                        author=author,
                        source="manual",
                        regular_price=data["price"],
                        observed_at=data["observed_at"],
                        product_url=data.get("product_url", ""),
                        label_photo_url=data.get("label_photo_url", ""),
                        catalog_name=mapping.product.description[:300],
                    )
        self.stdout.write(
            f"{len(rows)} leituras validadas. Gravação {'sim' if options['gravar'] else 'não'}."
        )
