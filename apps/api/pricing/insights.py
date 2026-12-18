import csv
import io
import os
import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError as ModelError
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from .audit import record_audit
from .comparison import sale_unit
from .management.commands.daily_scheduler import DEFAULT, MODES
from .models import (
    AutomationPlan,
    CollectionJob,
    CollectionRun,
    DailyReport,
    Mapping,
    MasterProduct,
    PriceObservation,
    ProductEAN,
    ProductList,
    Retailer,
)
from .normalization import normalize_gtin
from .permissions import IsAdminOrProgrammer


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
def series(request, list_id):
    group = get_object_or_404(ProductList, pk=list_id, archived=False)
    days = request.GET.get("days", "30")
    if days not in ("7", "15", "30", "90", "180", "365"):
        raise ValidationError("Período inválido.")
    ids = group.items.filter(active=True, product__active=True).values("product_id")
    qs = PriceObservation.objects.filter(
        mapping__product_id__in=ids,
        mapping__retailer__active=True,
        status=PriceObservation.Status.SUCCESS,
        regular_price__gt=0,
        observed_at__gte=timezone.now() - timedelta(days=int(days)),
    ).exclude(availability="indisponivel")
    product = request.GET.get("product")
    if product:
        if not product.isdigit():
            raise ValidationError("Produto inválido.")
        qs = qs.filter(mapping__product_id=product)
    elif int(days) > 30:
        raise ValidationError("Escolha um produto para períodos longos.")
    # Keep the last successful reading for each local calendar day.
    points = {}
    for pid, rid, date, price, promo, unit, club in (
        qs.order_by("observed_at", "pk")
        .values_list(
            "mapping__product_id",
            "mapping__retailer_id",
            "observed_at",
            "regular_price",
            "promotional_price",
            "sale_unit",
            "club_price",
        )
        .iterator()
    ):
        local = timezone.localtime(date)
        points[pid, rid, local.date()] = [
            pid,
            rid,
            local.isoformat(timespec="seconds"),
            price,
            promo,
            sale_unit(unit),
            club,
        ]
    return Response(
        {
            "points": list(points.values()),
            "archives": list(group.dailyreport_set.order_by("-day").values("id", "day")[:31]),
        }
    )


@extend_schema(responses=OpenApiTypes.BINARY)
@api_view(["GET"])
def archive(request, pk):
    report = get_object_or_404(DailyReport, pk=pk, product_list__archived=False)
    result = HttpResponse(
        bytes(report.content),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    result["Content-Disposition"] = f'attachment; filename="pompeia-{report.day}.xlsx"'
    return result


def slots():
    plan = AutomationPlan.objects.filter(pk=1).first()
    if plan and plan.slots:
        return plan.slots
    times = os.getenv("COLETA_HORARIO_LOCAL", DEFAULT).split(",")
    return [
        {"time": t.strip(), "mode": MODES.get(t.strip(), "full") if len(times) > 1 else "full"}
        for t in times
    ]


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
def operations(request):
    running = CollectionRun.objects.filter(status__in=["na_fila", "executando"]).values_list(
        "id", flat=True
    )
    recent = CollectionRun.objects.order_by("-pk").values_list("pk", flat=True)[:12]
    runs = (
        CollectionRun.objects.filter(Q(pk__in=running) | Q(pk__in=recent))
        .annotate(
            total=Count("jobs"),
            waiting=Count("jobs", filter=Q(jobs__status__in=["na_fila", "reservado", "retentar"])),
            failed=Count("jobs", filter=Q(jobs__status="falhou")),
            deferred=Count("jobs", filter=Q(jobs__status="adiado")),
        )
        .order_by("-waiting", "-pk")
        .values(
            "id",
            "status",
            "kind",
            "total",
            "waiting",
            "failed",
            "deferred",
            "started_at",
            "finished_at",
        )
    )
    shops = []
    now = timezone.now()
    for shop in Retailer.objects.filter(active=True).select_related("network_state"):
        state = getattr(shop, "network_state", None)
        jobs = CollectionJob.objects.filter(retailer=shop, updated_at__gte=now - timedelta(days=1))
        failures = jobs.filter(status="falhou")
        shops.append(
            {
                "name": shop.name,
                "id": shop.id,
                "error": (state.last_error if state else "")
                or failures.order_by("-updated_at").values_list("error_message", flat=True).first()
                or "",
                "last": state.last_success_at if state else None,
                "paused": state.is_paused if state else False,
                "failures": failures.count(),
                "pending": shop.jobs.filter(
                    status__in=["na_fila", "reservado", "retentar"]
                ).count(),
            }
        )
    return Response(
        {
            "runs": list(runs),
            "received": PriceObservation.objects.filter(
                status=PriceObservation.Status.SUCCESS, observed_at__gte=now - timedelta(days=1)
            ).count(),
            "last_task": CollectionJob.objects.order_by("-updated_at")
            .values_list("updated_at", flat=True)
            .first(),
            "shops": shops,
            "slots": slots(),
            "ttl": settings.PRICING_STALE_PRICE_HOURS,
            "queries": list(
                Mapping.objects.filter(evidence__has_key="generated_search_term")
                .order_by("-updated_at")
                .values(
                    "product__description", "retailer__name", "evidence__generated_search_term"
                )[:8]
            ),
        }
    )


@extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@permission_classes([IsAdminOrProgrammer])
@transaction.atomic
def configure(request):
    values = request.data.get("slots")
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 12
        or not all(
            isinstance(v, dict)
            and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(v.get("time")))
            and v.get("mode") in ("full", "prices", "discover", "retry")
            for v in values
        )
    ):
        raise ValidationError("Revise os horários e modos.")
    if len({v["time"] for v in values}) != len(values) or "full" not in [v["mode"] for v in values]:
        raise ValidationError("Inclua uma coleta completa e evite horários repetidos.")
    before = slots()
    plan, _ = AutomationPlan.objects.update_or_create(
        pk=1, defaults={"slots": sorted(values, key=lambda v: v["time"])}
    )
    record_audit(
        request.user,
        "agenda.atualizada",
        plan,
        before={"slots": before},
        after={"slots": plan.slots},
    )
    return Response({"slots": plan.slots})


@extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@permission_classes([IsAdminOrProgrammer])
@transaction.atomic
def enrich(request):
    return Response(import_metadata(request.FILES.get("file"), request.user))


@transaction.atomic
def import_metadata(file, user=None):
    if not file or file.size > 2_000_000:
        raise ValidationError("Envie um CSV de até 2 MB.")
    try:
        reader = csv.DictReader(io.StringIO(file.read().decode("utf-8-sig")), delimiter=";")
        if not reader.fieldnames or "erp" not in reader.fieldnames:
            raise ValidationError("A coluna erp é obrigatória.")
        total = added = 0
        for line, row in enumerate(reader, 2):
            p = (
                MasterProduct.objects.select_for_update()
                .filter(erp_code=row["erp"].strip())
                .first()
            )
            if not p:
                raise ValidationError(f"ERP desconhecido na linha {line}.")
            for key, field in (
                ("categoria", "category"),
                ("departamento", "department"),
                ("comprador", "buyer"),
                ("fornecedor", "supplier"),
                ("marca", "brand"),
                ("imagem", "image_url"),
            ):
                if row.get(key):
                    setattr(p, field, row[key].strip())
            if row.get("prioridade"):
                p.priority = int(row["prioridade"])
                if not 0 <= p.priority <= 3:
                    raise ValidationError("Prioridade de 0 a 3.")
            if row.get("sinonimos"):
                p.aliases = [s.strip() for s in row["sinonimos"].split("|") if s.strip()][:3]
            p.full_clean()
            p.save()
            for code in (row.get("ean") or "").split("|"):
                if not code.strip():
                    continue
                gtin = normalize_gtin(code)
                if not gtin or ProductEAN.objects.filter(gtin14=gtin).exclude(product=p).exists():
                    raise ValidationError(f"EAN inválido ou em conflito na linha {line}.")
                _, created = ProductEAN.objects.get_or_create(gtin14=gtin, defaults={"product": p})
                added += int(created)
            record_audit(user, "produto.enriquecido", p, after={"linha": line})
            total += 1
    except (ModelError, UnicodeError, ValueError, AttributeError, csv.Error) as error:
        raise ValidationError(
            "Confira codificação UTF-8, prioridade e delimitador ponto e vírgula."
        ) from error
    return {"total": total, "added": added}


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
def supplements(request):
    import json
    from pathlib import Path

    try:
        data = json.loads(Path("/result/offers.json").read_text())
    except (OSError, ValueError):
        return Response({"ready": False, "rows": []})
    today = str(timezone.localdate())
    shops = set(Retailer.objects.filter(active=True).values_list("slug", flat=True))
    return Response(
        {
            "ready": True,
            "rows": [r for r in data if r["shop"] in shops and r["start"] <= today <= r["end"]],
        }
    )


@extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@permission_classes([IsAdminOrProgrammer])
@transaction.atomic
def probe(request, retailer_id):
    shop = get_object_or_404(Retailer, pk=retailer_id, active=True, verified=True)
    mapping = (
        Mapping.objects.filter(retailer=shop, status=Mapping.Status.CONFIRMED, product__active=True)
        .order_by("-last_validated_at", "pk")
        .first()
    )
    if not mapping:
        raise ValidationError("Sem produto confirmado para teste.")
    key = f"probe:{shop.pk}:{timezone.now():%Y%m%d%H%M}"
    run, created = CollectionRun.objects.get_or_create(
        idempotency_key=key,
        defaults={"kind": CollectionRun.Kind.GLOBAL, "started_by": request.user},
    )
    if created:
        CollectionJob.objects.create(
            run=run,
            mapping=mapping,
            product=mapping.product,
            retailer=shop,
            kind=CollectionJob.Kind.COLLECT,
            priority=15,
            idempotency_key=key,
        )
        record_audit(request.user, "mercado.teste", shop, after={"run": run.pk})
    return Response({"run": run.pk})
