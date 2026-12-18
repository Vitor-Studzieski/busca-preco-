from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Subquery, Value, When
from django.utils import timezone

from .models import CollectionJob, ProductEAN
from .product_specs import versions

MARKET_ORDER = ("atacadao-marilia", "lider-herculandia", "lider-pompeia")


def prioritize(jobs):
    pending = (
        CollectionJob.objects.filter(
            run_id=OuterRef("run_id"),
            retailer_id=OuterRef("retailer_id"),
            status__in=["na_fila", "reservado", "retentar"],
        )
        .order_by()
        .values("retailer_id")
        .annotate(n=Count("id"))
        .values("n")
    )
    gtin = ProductEAN.objects.filter(product_id=OuterRef("product_id"))
    return jobs.annotate(
        has_gtin=Exists(gtin),
        market_pending=Subquery(pending[:1]),
        market_rank=Case(
            *[When(retailer__slug=slug, then=Value(i)) for i, slug in enumerate(MARKET_ORDER)],
            default=Value(len(MARKET_ORDER)),
            output_field=IntegerField(),
        ),
    ).order_by(
        "-priority", "-has_gtin", "-market_pending", "market_rank", "next_attempt_at", "created_at"
    )


def stamp_run(run) -> None:
    if "versions" not in run.totals:
        run.totals = {
            **run.totals,
            "versions": versions(),
            "version_recorded_at": timezone.now().isoformat(),
        }
        run.save(update_fields=["totals"])


def queue_snapshot() -> list[dict]:
    from django.db.models import Min

    rows = (
        CollectionJob.objects.filter(run__status__in=["na_fila", "executando"])
        .values("retailer__slug", "status")
        .annotate(count=Count("id"), oldest=Min("created_at"))
    )
    return [
        {
            "mercado": r["retailer__slug"],
            "status": r["status"],
            "quantidade": r["count"],
            "idade_segundos": max(0, int((timezone.now() - r["oldest"]).total_seconds())),
        }
        for r in rows
    ]
