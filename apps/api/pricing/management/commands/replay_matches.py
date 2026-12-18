import csv
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand

from pricing.catalog_engine import match_product
from pricing.models import CellState


class Command(BaseCommand):
    help = "Reavalia o índice sem alterar vínculos ou observações."

    def add_arguments(self, parser):
        parser.add_argument("--run", type=int, required=True)
        parser.add_argument("--output", default="outputs/v2/reavaliacao.csv")

    def handle(self, *args, **options):
        states = CellState.State
        cells = CellState.objects.filter(
            run_id=options["run"], state__in=[states.AMBIGUOUS, states.REJECTED, states.CANDIDATE]
        ).select_related("product", "retailer")
        path = Path(options["output"])
        path.parent.mkdir(parents=True, exist_ok=True)
        counts = Counter()
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                [
                    "erp",
                    "mercado",
                    "antes",
                    "depois_simulado",
                    "motivo",
                    "elegiveis",
                    "primeiro",
                    "pendencias",
                ]
            )
            for cell in cells.iterator():
                layer, item, ranked = match_product(cell.product, cell.retailer)
                eligible = [e for _, e in ranked if not e["vetoes"]]
                state = (
                    states.REJECTED
                    if not eligible
                    else states.AMBIGUOUS
                    if len(eligible) > 1
                    else states.CANDIDATE
                )
                reason = (
                    "todos com conflito"
                    if not eligible
                    else "mais de uma opção"
                    if len(eligible) > 1
                    else "uma opção sem conflito"
                )
                if item:
                    state = "proposta_" + layer
                    reason = "exige validação de identidade e detalhe"
                first = ranked[0][0].name if ranked else ""
                missing = eligible[0]["missing_identity"] if eligible else []
                writer.writerow(
                    [
                        cell.product.erp_code,
                        cell.retailer.slug,
                        cell.state,
                        state,
                        reason,
                        len(eligible),
                        first,
                        ", ".join(missing),
                    ]
                )
                counts[(cell.state, state)] += 1
        self.stdout.write(str(counts))
