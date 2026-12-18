import csv
import hashlib
from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pricing.models import GroundTruth, MasterProduct, Retailer, User


def product_split(code: str) -> str:
    bucket = int(hashlib.sha256(code.encode()).hexdigest()[:8], 16) % 5
    return "teste" if bucket == 0 else "treino"


class Command(BaseCommand):
    help = "Valida achados humanos e separa produtos por conjunto."

    def add_arguments(self, parser):
        parser.add_argument("arquivo")
        parser.add_argument("--autor", required=True)
        parser.add_argument("--gravar", action="store_true")

    def handle(self, *args, **options):
        try:
            author = User.objects.get(email=options["autor"])
            rows = []
            seen = set()
            with Path(options["arquivo"]).open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    code, market = row["codigo_erp"].strip(), row["mercado"].strip()
                    product = MasterProduct.objects.get(erp_code=code)
                    retailer = Retailer.objects.get(slug=market)
                    url = row["url_do_produto_no_site"].strip()
                    label = row["rotulo"].strip()
                    date = datetime.fromisoformat(row["data"])
                    if timezone.is_naive(date) or date > timezone.now():
                        raise ValueError("Data exige fuso e não pode ser futura.")
                    from pricing.connectors import get_connector
                    from pricing.connectors.http import SafeHTTPClient

                    SafeHTTPClient(
                        get_connector(retailer.connector_key).allowed_hosts
                    ).validate_url(url)
                    if (
                        label not in {"igual", "diferente", "sem_equivalente"}
                        or not row["termo_que_digitei"].strip()
                    ):
                        raise ValueError("Rótulo ou termo inválido.")
                    key = (code, market, url)
                    if key in seen:
                        raise ValueError("Linha duplicada.")
                    seen.add(key)
                    rows.append(
                        (
                            product,
                            retailer,
                            url,
                            label,
                            row["termo_que_digitei"],
                            date,
                            product_split(code),
                        )
                    )
            if not rows:
                raise ValueError("Arquivo vazio.")
        except Exception as error:
            raise CommandError(str(error)) from error
        if options["gravar"]:
            with transaction.atomic():
                for product, retailer, url, label, term, date, split in rows:
                    GroundTruth.objects.update_or_create(
                        product=product,
                        retailer=retailer,
                        url=url,
                        defaults={
                            "label": label,
                            "search_term": term,
                            "reviewed_at": date,
                            "author": author,
                            "split": split,
                        },
                    )
        self.stdout.write(
            f"{len(rows)} achados validados. Gravação {'sim' if options['gravar'] else 'não'}."
        )
