import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from pricing.connectors import get_connector
from pricing.connectors.http import SafeHTTPClient
from pricing.models import Mapping, MappingCandidate, MasterProduct, Retailer


class Command(BaseCommand):
    help = "Registra exemplos rotulados para o benchmark."

    def add_arguments(self, parser):
        parser.add_argument("--seed", action="store_true")
        parser.add_argument("--erp")
        parser.add_argument("--mercado")
        parser.add_argument("--url", default="")
        parser.add_argument("--id-externo", default="")
        parser.add_argument("--rotulo", choices=["igual", "diferente", "ausente"])
        parser.add_argument("--arquivo", default="tests/benchmark/gold.csv")

    def handle(self, *args, **options):
        path = Path(options["arquivo"])
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = set()
        if path.exists():
            with path.open(encoding="utf-8", newline="") as stream:
                rows.update(tuple(row) for row in list(csv.reader(stream))[1:])
        if options["seed"]:
            for mapping in Mapping.objects.filter(status=Mapping.Status.CONFIRMED).select_related(
                "product", "retailer"
            ):
                rows.add(
                    (
                        mapping.product.erp_code,
                        mapping.retailer.slug,
                        mapping.external_id or mapping.product_url,
                        "igual",
                    )
                )
            for candidate in MappingCandidate.objects.filter(dismissed=True).select_related(
                "product", "retailer"
            ):
                rows.add(
                    (
                        candidate.product.erp_code,
                        candidate.retailer.slug,
                        candidate.external_id or candidate.product_url,
                        "diferente",
                    )
                )
        else:
            product = MasterProduct.objects.filter(erp_code=options["erp"]).first()
            retailer = Retailer.objects.filter(slug=options["mercado"]).first()
            if not product or not retailer or not options["rotulo"]:
                raise CommandError("Informe ERP, mercado e rótulo válidos.")
            key = options["id_externo"] or options["url"]
            if options["rotulo"] != "ausente" and not key:
                raise CommandError("Informe URL ou ID externo.")
            if options["url"]:
                connector = get_connector(retailer.connector_key)
                SafeHTTPClient(connector.allowed_hosts).validate_url(options["url"])
            rows.add((product.erp_code, retailer.slug, key, options["rotulo"]))
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["produto_erp", "mercado", "external_id_ou_url", "rotulo"])
            writer.writerows(sorted(rows))
        self.stdout.write(f"{len(rows)} exemplos em {path}.")
