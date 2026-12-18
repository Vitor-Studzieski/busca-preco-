import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand

from pricing.catalog_engine import match_product
from pricing.models import MasterProduct, Retailer


class Command(BaseCommand):
    help = "Mede recuperação e precisão de vínculos automáticos separadamente."

    def add_arguments(self, parser):
        parser.add_argument("--arquivo", default="tests/benchmark/gold.csv")
        parser.add_argument("--saida", default="tests/benchmark/relatorio.json")

    def handle(self, *args, **options):
        with Path(options["arquivo"]).open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        groups = {}
        for row in rows:
            key = (row["produto_erp"], row["mercado"])
            groups.setdefault(key, []).append(row)
        results = []
        for (erp, market), labels in groups.items():
            product = MasterProduct.objects.filter(erp_code=erp).first()
            retailer = Retailer.objects.filter(slug=market).first()
            if not product or not retailer:
                continue
            layer, chosen, ranked = match_product(product, retailer)
            positive = {r["external_id_ou_url"] for r in labels if r["rotulo"] == "igual"}
            negative = {r["external_id_ou_url"] for r in labels if r["rotulo"] == "diferente"}

            def matches(item, keys):
                return bool(item and ({item.external_id, item.product_url} - {""}) & keys)

            results.append(
                {
                    "produto_erp": erp,
                    "mercado": market,
                    "layer": layer,
                    "positive": bool(positive),
                    "negative": bool(negative),
                    "retrieved": any(matches(item, positive) for item, _ in ranked),
                    "correct": matches(chosen, positive),
                    "automatic": bool(chosen),
                }
            )
        positives = [r for r in results if r["positive"]]
        automatic = [r for r in results if r["automatic"]]
        report = {
            "cases": len(results),
            "positive_cases": len(positives),
            "negative_cases": sum(r["negative"] for r in results),
            "automatic_cases": len(automatic),
            "candidate_recall": sum(r["retrieved"] for r in positives) / len(positives)
            if positives
            else None,
            "automatic_precision": sum(r["correct"] for r in automatic) / len(automatic)
            if automatic
            else None,
            "review_rate": sum(r["layer"] == "C" for r in results) / len(results)
            if results
            else None,
            "results": results,
        }
        path = Path(options["saida"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.stdout.write(json.dumps({k: v for k, v in report.items() if k != "results"}))
