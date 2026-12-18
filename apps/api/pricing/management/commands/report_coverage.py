import csv
import json
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand
from django.utils import timezone

from pricing.health import connector_status
from pricing.models import CellState, ListItem, Mapping, Retailer
from pricing.states import resolve_cell


class Command(BaseCommand):
    help = "Exporta cobertura vigente e causas por produto e unidade."

    def add_arguments(self, parser):
        parser.add_argument("--directory", default="outputs/cobertura")

    def handle(self, *args, **options):
        path = Path(options["directory"])
        path.mkdir(parents=True, exist_ok=True)
        items = ListItem.objects.filter(
            active=True, product__active=True, product_list__archived=False
        ).select_related("product", "product_list")
        markets = list(Retailer.objects.filter(active=True))
        mappings = {
            (m.product_id, m.retailer_id): m
            for m in Mapping.objects.select_related(
                "product", "retailer", "current_price__observation"
            )
        }
        latest = {}
        for cell in CellState.objects.order_by("-run_id").iterator():
            latest.setdefault((cell.product_id, cell.retailer_id), cell)
        health = {market.pk: connector_status(market) for market in markets}
        counts = {}
        with (
            (path / "celulas.csv").open("w", encoding="utf-8", newline="") as stream,
            (path / "sem_preco.csv").open("w", encoding="utf-8", newline="") as missing_stream,
        ):
            writer = csv.writer(stream)
            missing_writer = csv.writer(missing_stream)
            header = ["lista", "erp", "produto", "mercado", "estado", "causa", "preco_vigente"]
            writer.writerow(header)
            missing_writer.writerow(header)
            for item in items.iterator():
                for market in markets:
                    mapping = mappings.get((item.product_id, market.pk))
                    state, reason, _, observation = resolve_cell(mapping)
                    cell = latest.get((item.product_id, market.pk))
                    if not observation and cell and cell.reason_code != "aguardando_rodada":
                        state, reason = cell.state, cell.reason_code
                        if state == CellState.State.PRICE:
                            state, reason = CellState.State.PARTIAL, "preco_sem_vigencia"
                    if not market.verified and not observation:
                        if market.connector_key == "tauste" and not health[market.pk].get(
                            "feed_valid"
                        ):
                            state, reason = CellState.State.SOURCE, "tauste_feed_missing_or_stale"
                        else:
                            state, reason = CellState.State.UNVERIFIED, "conector_nao_verificado"
                    counts.setdefault(market.slug, Counter())[state] += 1
                    row = [
                        item.product_list.name,
                        item.product.erp_code,
                        item.product.description,
                        market.slug,
                        state,
                        reason,
                        observation.regular_price if observation else "",
                    ]
                    writer.writerow(row)
                    if not observation:
                        missing_writer.writerow(row)
        report = {
            "generated_at": timezone.now().isoformat(),
            "scope": "Preços vigentes locais e evidências existentes, sem nova coleta",
            "markets": {market: dict(states) for market, states in counts.items()},
        }
        (path / "resumo.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self.stdout.write(json.dumps(report, ensure_ascii=False))
