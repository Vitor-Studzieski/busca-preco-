import csv
import json
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.core.management.base import BaseCommand, CommandError

from pricing.models import CollectionRun, MatchAttempt


def identity(url: str) -> tuple[str, str]:
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname or not parts.path.strip("/"):
        raise CommandError("URL de produto inválida.")
    return parts.hostname, unquote(parts.path).rstrip("/")


class Command(BaseCommand):
    help = "Avalia somente as tentativas já gravadas, sem realimentar buscas."

    def add_arguments(self, parser):
        parser.add_argument("--run", type=int, required=True)
        parser.add_argument("--arquivo", default="data/gabarito/achados_manuais.csv")

    def handle(self, *args, **options):
        run = CollectionRun.objects.get(pk=options["run"])
        if not run.finished_at:
            raise CommandError("Aguarde o fechamento da rodada.")
        saved = {
            (a.product.erp_code, a.retailer.slug): a
            for a in MatchAttempt.objects.filter(run=run)
            .select_related("product", "retailer")
            .order_by("pk")
        }
        result = defaultdict(dict)
        with Path(options["arquivo"]).open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                market = row["mercado"]
                code = row["codigo_erp"]
                cases = result[market]
                if (
                    not row["url_do_produto_no_site"].strip()
                    or not row["termo_que_digitei"].strip()
                ):
                    continue
                target = identity(row["url_do_produto_no_site"])
                attempt = saved.get((code, market))
                ranked = attempt.top_candidates if attempt else []
                cases[code] = any(c.get("url") and identity(c["url"]) == target for c in ranked[:5])
        for market, cases in result.items():
            self.stdout.write(
                json.dumps(
                    {
                        "mercado": market,
                        "n": len(cases),
                        "top5": sum(cases.values()),
                        "recall": sum(cases.values()) / len(cases) if len(cases) >= 20 else None,
                    }
                )
            )
