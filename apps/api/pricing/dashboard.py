from decimal import Decimal

from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .comparison import retailer_source_available, sale_unit
from .models import CollectionJob, CollectionRun, Mapping


def collection_summary(product_list):
    run = (
        CollectionRun.objects.filter(
            Q(product_list=product_list)
            | Q(product_list__isnull=True, kind=CollectionRun.Kind.SCHEDULED)
        )
        .order_by("-id")
        .first()
    )
    if not run:
        return None
    counts = {
        row["status"]: row["n"]
        for row in run.jobs.order_by().values("status").annotate(n=Count("id"))
    }
    total = sum(counts.values())
    waiting = sum(
        counts.get(status, 0)
        for status in (
            CollectionJob.Status.QUEUED,
            CollectionJob.Status.LEASED,
            CollectionJob.Status.RETRY,
        )
    )
    return {"id": run.pk, "status": run.status, "total": total, "processed": total - waiting}


def dashboard_summary(rows, retailers, *, now=None):
    """Summarize the same cells returned by the comparison endpoint."""
    now = now or timezone.now()
    markets = {
        shop.pk: {
            "retailer_id": shop.pk,
            "total": 0,
            "exact": 0,
            "similar": 0,
            "unknown_stock": 0,
            "pending": 0,
            "last_observed_at": None,
            "source_available": retailer_source_available(shop),
        }
        for shop in retailers
    }
    comparable = 0
    indicative = []
    for row in rows:
        if any(cell["difference"] is not None for cell in row["cells"]):
            comparable += 1
        reference = next((c for c in row["cells"] if c["retailer"].is_reference), None)
        if reference and reference["state"] in {"comparavel", "estoque_desconhecido"}:
            own = reference.get("current_price")
            if (
                own
                and reference.get("equivalence", Mapping.Equivalence.EXACT)
                == Mapping.Equivalence.EXACT
            ):
                unit = sale_unit(own.sale_unit)
                peers = [
                    c
                    for c in row["cells"]
                    if not c["retailer"].is_reference
                    and c["state"] in {"comparavel", "estoque_desconhecido"}
                    and c.get("equivalence", Mapping.Equivalence.EXACT) == Mapping.Equivalence.EXACT
                    and c.get("current_price")
                    and c["current_price"].regular_price
                    and unit
                    and sale_unit(c["current_price"].sale_unit) == unit
                ]
                if own.regular_price and peers:
                    best = min(peers, key=lambda c: c["current_price"].regular_price)
                    if "estoque_desconhecido" in {reference["state"], best["state"]}:
                        price = best["current_price"].regular_price
                        indicative.append(
                            {
                                "product_id": row["product"].pk,
                                "description": row["product"].description,
                                "retailer": best["retailer"].name,
                                "reference_price": str(own.regular_price),
                                "other_price": str(price),
                                "difference_percent": str(
                                    ((own.regular_price - price) / price * 100).quantize(
                                        Decimal("0.01")
                                    )
                                ),
                            }
                        )
        for cell in row["cells"]:
            market = markets[cell["retailer"].pk]
            market["total"] += 1
            observation = cell.get("current_price")
            audited = cell.get("correlacao_auditada")
            unknown = cell.get("oferta_estoque_desconhecido")
            observed_at = None
            if observation and cell["state"] in {"comparavel", "estoque_desconhecido"}:
                key = (
                    "exact"
                    if cell.get("equivalence", Mapping.Equivalence.EXACT)
                    == Mapping.Equivalence.EXACT
                    else "similar"
                )
                market[key] += 1
                if cell["state"] == "estoque_desconhecido":
                    market["unknown_stock"] += 1
                observed_at = observation.observed_at
            elif audited:
                market["similar"] += 1
                observed_at = parse_datetime(audited.get("consultado_em") or "")
            elif unknown:
                market["exact" if unknown.get("tipo") == "exato" else "similar"] += 1
                market["unknown_stock"] += 1
                observed_at = parse_datetime(unknown.get("consultado_em") or "")
            else:
                market["pending"] += 1
            if observed_at and timezone.is_aware(observed_at):
                previous = market["last_observed_at"]
                if previous is None or observed_at > previous:
                    market["last_observed_at"] = observed_at
    return {
        "generated_at": now,
        "products": len(rows),
        "comparable_products": comparable,
        "indicative_products": len(indicative),
        "indicative_opportunities": sorted(
            indicative, key=lambda item: item["difference_percent"], reverse=True
        )[:6],
        "markets": list(markets.values()),
    }
