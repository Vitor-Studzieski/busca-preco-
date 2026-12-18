import os
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from types import SimpleNamespace

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .auto_mapping import (
    _safe_llm_semantic_match,
    assess_candidate,
    find_exact_priced_candidate,
    semantic_candidate_evidence,
    strict_catalog_identity,
)
from .models import (
    CollectionJob,
    CollectionRun,
    ListItem,
    Mapping,
    ProductList,
    Retailer,
)
from .normalization import hard_match_veto, normalize_description, parse_measurements


@lru_cache(maxsize=4)
def _valid_tauste_feed(path, modified_ns, minute):
    from .connectors.base import ConnectorError
    from .connectors.tauste_feed import load_feed

    try:
        return bool(load_feed())
    except ConnectorError:
        return False


def retailer_source_available(retailer):
    if retailer.connector_key != "tauste":
        return True
    path = os.getenv("TAUSTE_FEED", "/feeds/tauste-marilia.json")
    try:
        modified = os.stat(path).st_mtime_ns
    except OSError:
        return False
    return _valid_tauste_feed(path, modified, int(timezone.now().timestamp() // 60))


@transaction.atomic
def queue_confirmed_collection(mapping, *, user=None):
    mapping = Mapping.objects.select_for_update().get(pk=mapping.pk)
    if mapping.status != Mapping.Status.CONFIRMED or not mapping.has_direct_key:
        return None
    active = CollectionJob.objects.filter(
        mapping=mapping,
        kind=CollectionJob.Kind.COLLECT,
        status__in=[
            CollectionJob.Status.QUEUED,
            CollectionJob.Status.LEASED,
            CollectionJob.Status.RETRY,
        ],
        run__status__in=[CollectionRun.Status.QUEUED, CollectionRun.Status.RUNNING],
    ).first()
    if active:
        return active
    run = CollectionRun.objects.create(
        kind=CollectionRun.Kind.GLOBAL,
        started_by=user,
        idempotency_key=f"manual:{mapping.pk}:{uuid.uuid4()}",
    )
    return CollectionJob.objects.create(
        run=run,
        mapping=mapping,
        product=mapping.product,
        retailer=mapping.retailer,
        kind=CollectionJob.Kind.COLLECT,
        idempotency_key=f"{run.pk}:{mapping.pk}:collect",
        priority=12,
    )


def _verified_catalog_name(mapping, name, measure=""):
    if mapping.evidence.get("auto_match", {}).get("structured_v2"):
        from .auto_mapping import structured_snapshot_matches

        return structured_snapshot_matches(mapping, name, mapping.catalog_brand, measure)
    if mapping.equivalence != Mapping.Equivalence.EXACT:
        return bool(
            name
            and mapping.method == Mapping.Method.MANUAL
            and normalize_description(name) == normalize_description(mapping.catalog_name)
        )
    if name and measure and parse_measurements(name)["amount"] is None:
        name = f"{name} {measure}"
    if not name:
        return False
    if strict_catalog_identity(mapping.product.description, name):
        return True
    # Apply the same identity checks used when confirming and collecting a listing.
    candidate = SimpleNamespace(
        dismissed=False,
        product_id=mapping.product_id,
        retailer_id=mapping.retailer_id,
        generated_at=timezone.now(),
        external_id=mapping.external_id,
        external_sku=mapping.external_sku,
        external_gtin=mapping.external_gtin,
        product_url=mapping.product_url,
        name=name,
        brand=mapping.catalog_brand,
        measure=measure,
        evidence=mapping.evidence.get("candidate_evidence", {}),
    )
    if assess_candidate(mapping, candidate):
        return True
    evidence = mapping.evidence.get("auto_match", {})
    return bool(
        evidence.get("rule") == "llama_semantic_match"
        and _safe_llm_semantic_match(mapping, candidate, evidence)
        and semantic_candidate_evidence(mapping, candidate)
    )


def _verified_observation(mapping, observation):
    return _verified_catalog_name(mapping, observation.catalog_name, mapping.catalog_measure)


def comparable_observation(mapping, *, now=None):
    now = now or timezone.now()
    cutoff = now - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
    if mapping.status != Mapping.Status.CONFIRMED:
        return None
    if not retailer_source_available(mapping.retailer):
        return None
    if not _verified_catalog_name(mapping, mapping.catalog_name, mapping.catalog_measure):
        return None
    current = getattr(mapping, "current_price", None)
    if current is None:
        return None
    observation = current.observation
    if observation.source != "automatico":
        return None
    if not _verified_observation(mapping, observation):
        return None
    if observation.status != observation.Status.SUCCESS or observation.regular_price is None:
        return None
    if observation.observed_at < cutoff:
        return None
    if observation.availability == "indisponivel":
        return None
    return observation


def unavailable_price_observation(mapping, *, now=None):
    """Expose a fresh catalog price while keeping it out of price comparisons."""
    now = now or timezone.now()
    cutoff = now - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
    if mapping.status != Mapping.Status.CONFIRMED:
        return None
    if not retailer_source_available(mapping.retailer):
        return None
    if not _verified_catalog_name(mapping, mapping.catalog_name, mapping.catalog_measure):
        return None
    current = getattr(mapping, "current_price", None)
    if current is None:
        return None
    observation = current.observation
    if observation.source != "automatico":
        return None
    if not _verified_observation(mapping, observation):
        return None
    if (
        observation.status != observation.Status.SUCCESS
        or observation.regular_price is None
        or observation.observed_at < cutoff
        or observation.availability != "indisponivel"
    ):
        return None
    return observation


def _unique_exact_price_candidate(product, candidates, *, now, mapping=None):
    if mapping:
        return find_exact_priced_candidate(mapping, candidates, now=now)
    cutoff = now - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
    matches = [
        candidate
        for candidate in candidates
        if candidate.observed_price
        and candidate.observed_price > 0
        and candidate.generated_at >= cutoff
        and normalize_description(candidate.name) == product.normalized_description
        and not hard_match_veto(
            {"description": product.description, "brand": product.brand},
            {
                "name": candidate.name,
                "brand": candidate.brand,
                "measure": candidate.measure,
            },
        )
    ]
    return matches[0] if len(matches) == 1 else None


def price_cell(mapping, retailer, *, product=None, candidates=(), now=None):
    now = now or timezone.now()
    source_available = retailer_source_available(retailer)
    product = product or (mapping.product if mapping else None)
    candidate_count = len(candidates)
    observation = comparable_observation(mapping, now=now) if mapping else None
    unavailable_observation = unavailable_price_observation(mapping, now=now) if mapping else None
    search_candidate = (
        _unique_exact_price_candidate(product, candidates, now=now, mapping=mapping)
        if product
        and not (
            mapping
            and mapping.status == Mapping.Status.CONFIRMED
            and (observation or unavailable_observation)
        )
        else None
    )
    if (
        not source_available
        or mapping
        and mapping.status
        in {
            Mapping.Status.NOT_SOLD,
            Mapping.Status.REJECTED,
        }
    ):
        search_candidate = None

    if mapping is None:
        if not source_available:
            state = "fonte_indisponivel"
        elif search_candidate:
            state = "preco_provisorio"
        elif candidate_count:
            state = "revisar_mapeamento"
        else:
            state = "pendente_mapeamento"
        return {
            "retailer": retailer,
            "mapping_status": "pendente",
            "external_id": "",
            "external_sku": "",
            "current_price": None,
            "search_candidate": search_candidate,
            "candidate_count": candidate_count,
            "state": state,
            "difference": None,
            "difference_percent": None,
        }
    if not source_available:
        state = "fonte_indisponivel"
    elif mapping.status == Mapping.Status.CONFIRMED and unavailable_observation:
        state = "indisponivel"
        observation = unavailable_observation
    elif mapping.status == Mapping.Status.DIVERGENT:
        state = "preco_provisorio" if search_candidate else "revisar"
    elif mapping.status == Mapping.Status.NOT_SOLD:
        state = "nao_vendido"
    elif mapping.status != Mapping.Status.CONFIRMED:
        if search_candidate:
            state = "preco_provisorio"
        elif candidate_count:
            state = "revisar_mapeamento"
        else:
            state = "pendente_mapeamento"
    elif observation is None:
        if search_candidate:
            state = "preco_provisorio"
        else:
            state = "desatualizado" if current_price_exists(mapping) else "aguardando_coleta"
    else:
        state = "comparavel" if observation.availability == "disponivel" else "estoque_desconhecido"
    return {
        "retailer": retailer,
        "mapping_status": mapping.status,
        "correlacao_llama": mapping.evidence.get("correlacao_llama"),
        "correlacao_auditada": fresh_audited_correlation(
            mapping.evidence.get("correlacao_auditada"), retailer, now=now
        )
        if source_available
        else None,
        "oferta_estoque_desconhecido": fresh_unavailable_stock_offer(
            mapping.evidence.get("oferta_estoque_desconhecido"), retailer, now=now
        )
        if source_available
        else None,
        "equivalence": mapping.equivalence,
        "external_id": mapping.external_id,
        "external_sku": mapping.external_sku,
        "current_price": observation,
        "search_candidate": search_candidate,
        "candidate_count": candidate_count,
        "state": state,
        "difference": None,
        "difference_percent": None,
    }


def current_price_exists(mapping):
    return getattr(mapping, "current_price", None) is not None


def fresh_audited_correlation(value, retailer, *, now=None):
    """Validate source, identity decision and observation age for an alternative."""
    from django.utils.dateparse import parse_datetime

    if not isinstance(value, dict) or value.get("tipo") not in {"correlato", "parecido"}:
        return None
    try:
        observed = parse_datetime(value.get("consultado_em") or "")
        price = Decimal(str(value.get("preco", "")))
        if not observed or timezone.is_naive(observed) or not price.is_finite() or price <= 0:
            return None
    except (ValueError, TypeError, InvalidOperation):
        return None
    now = now or timezone.now()
    if not now - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS) <= observed <= now:
        return None
    if (
        value.get("filial") != retailer.slug
        or not value.get("id_externo")
        or value.get("correspondencia_validada") is not True
    ):
        return None
    return value


def fresh_unavailable_stock_offer(value, retailer, *, now=None):
    if not isinstance(value, dict) or value.get("tipo") not in {"exato", "similar"}:
        return None
    if value.get("estoque") in {"disponivel", "indisponivel"}:
        return None
    checked = fresh_audited_correlation({**value, "tipo": "correlato"}, retailer, now=now)
    return value if checked else None


def sale_unit(value):
    value = (value or "").casefold().strip()
    return {"un": "unidade", "und": "unidade", "unid": "unidade", "quilo": "kg", "litro": "l"}.get(
        value, value
    )


def comparison_row(item, retailers, *, candidates_by_pair=None, now=None):
    now = now or timezone.now()
    mappings = {mapping.retailer_id: mapping for mapping in item.product.mappings.all()}
    candidates_by_pair = candidates_by_pair or {}
    cells = [
        price_cell(
            mappings.get(retailer.id),
            retailer,
            product=item.product,
            candidates=candidates_by_pair.get((item.product_id, retailer.id), ()),
            now=now,
        )
        for retailer in retailers
    ]
    reference = next((cell for cell in cells if cell["retailer"].is_reference), None)
    reference_observation = (
        reference["current_price"] if reference and reference["state"] == "comparavel" else None
    )
    if reference and reference.get("equivalence", "exato") != "exato":
        reference_observation = None
    if reference_observation and reference_observation.regular_price:
        reference_price = reference_observation.regular_price
        reference_unit = sale_unit(reference_observation.sale_unit)
        for cell in cells:
            observation = cell["current_price"]
            if (
                cell.get("equivalence", "exato") != "exato"
                or not observation
                or cell is reference
                or cell["state"] != "comparavel"
                or not observation.regular_price
            ):
                continue
            if not reference_unit or sale_unit(observation.sale_unit) != reference_unit:
                cell["state"] = "revisar"
                continue
            difference = reference_price - observation.regular_price
            percent = difference / observation.regular_price * Decimal("100")
            cell["difference"] = difference.quantize(Decimal("0.01"))
            cell["difference_percent"] = percent.quantize(Decimal("0.01"))
    statuses = {cell["state"] for cell in cells}
    if any(cell["difference"] is not None for cell in cells):
        row_state = "comparavel"
    elif "revisar" in statuses:
        row_state = "revisar"
    elif "desatualizado" in statuses:
        row_state = "desatualizado"
    elif "indisponivel" in statuses:
        row_state = "indisponivel"
    elif all(state == "nao_vendido" for state in statuses):
        row_state = "nao_vendido"
    elif "comparavel" in statuses:
        row_state = "sem_par"
    elif any(state == "preco_provisorio" for state in statuses):
        row_state = "preco_provisorio"
    elif any(state == "revisar_mapeamento" for state in statuses):
        row_state = "revisar_mapeamento"
    elif "aguardando_coleta" in statuses:
        row_state = "aguardando_coleta"
    else:
        row_state = "pendente_mapeamento"
    return {
        "item_id": item.id,
        "product": item.product,
        "state": row_state,
        "reference": reference,
        "cells": cells,
    }


@transaction.atomic
def create_collection_run(
    *, product_list: ProductList | None, kind: str, user=None, idempotency_key=None, mode="full"
):
    idempotency_key = idempotency_key or (
        f"{kind}:{product_list.pk if product_list else 'all'}:{uuid.uuid4()}"
    )
    run, created = CollectionRun.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            "kind": kind,
            "product_list": product_list,
            "started_by": user,
            "status": CollectionRun.Status.QUEUED,
        },
    )
    if not created:
        return run
    items = ListItem.objects.filter(
        active=True,
        product__active=True,
        product_list__archived=False,
    )
    if product_list:
        items = items.filter(product_list=product_list)
    products = list(items.values_list("product_id", flat=True).distinct())
    from .states import initialize_cells

    initialize_cells(
        run, products, Retailer.objects.filter(active=True).values_list("pk", flat=True)
    )
    if kind == CollectionRun.Kind.SCHEDULED and mode in ("full", "discover"):
        shops = list(Retailer.objects.filter(active=True).values_list("pk", flat=True))
        Mapping.objects.bulk_create(
            [Mapping(product_id=pid, retailer_id=rid) for pid in set(products) for rid in shops],
            ignore_conflicts=True,
        )
    mappings = Mapping.objects.filter(
        product_id__in=products,
        retailer__active=True,
        status=Mapping.Status.CONFIRMED,
    ).select_related("product", "retailer")
    if kind == CollectionRun.Kind.SCHEDULED:
        active = CollectionJob.objects.filter(
            status__in=[
                CollectionJob.Status.QUEUED,
                CollectionJob.Status.LEASED,
                CollectionJob.Status.RETRY,
            ],
            mapping__isnull=False,
        )
        mappings = mappings.exclude(pk__in=active.values("mapping_id"))
        if mode == "discover":
            mappings = mappings.none()
        if mode == "retry":
            mappings = mappings.exclude(
                current_price__observation__observed_at__gte=timezone.now() - timedelta(hours=3)
            )
    created = 0
    for mapping in mappings:
        key = f"{run.pk}:{mapping.pk}"
        _, was_created = CollectionJob.objects.get_or_create(
            idempotency_key=key,
            defaults={
                "run": run,
                "kind": CollectionJob.Kind.COLLECT,
                "product": mapping.product,
                "retailer": mapping.retailer,
                "mapping": mapping,
                "priority": 10
                if kind in {CollectionRun.Kind.LIST, CollectionRun.Kind.SCHEDULED}
                else 0,
            },
        )
        created += int(was_created)
    if kind == CollectionRun.Kind.SCHEDULED and mode != "prices":
        Mapping.objects.filter(
            product_id__in=products,
            retailer__active=True,
            status=Mapping.Status.NOT_SOLD,
            evidence__determined_automatically=True,
        ).update(status=Mapping.Status.UNRESOLVED, evidence={"reopened_after_empty_search": True})
        discovery_mappings = Mapping.objects.filter(
            product_id__in=products,
            retailer__active=True,
            status__in=[
                Mapping.Status.UNRESOLVED,
                Mapping.Status.CANDIDATE,
                Mapping.Status.DIVERGENT,
            ],
        ).select_related("product", "retailer")
        if mode == "retry":
            discovery_mappings = discovery_mappings.filter(
                jobs__status__in=[CollectionJob.Status.FAILED, CollectionJob.Status.DEFERRED],
                jobs__updated_at__gte=timezone.now() - timedelta(hours=4),
            ).distinct()
        active_discovery_ids = set(
            CollectionJob.objects.filter(
                mapping__in=discovery_mappings,
                kind=CollectionJob.Kind.DISCOVERY,
                status__in=[
                    CollectionJob.Status.QUEUED,
                    CollectionJob.Status.LEASED,
                    CollectionJob.Status.RETRY,
                ],
            ).values_list("mapping_id", flat=True)
        )
        for mapping in discovery_mappings:
            if mapping.pk in active_discovery_ids:
                continue
            key = f"{run.pk}:{mapping.pk}:discover"
            _, was_created = CollectionJob.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    "run": run,
                    "kind": CollectionJob.Kind.DISCOVERY,
                    "product": mapping.product,
                    "retailer": mapping.retailer,
                    "mapping": mapping,
                    "priority": 5
                    + min(3, mapping.product.priority)
                    + int(mapping.status == Mapping.Status.UNRESOLVED),
                },
            )
            created += int(was_created)
    if created == 0:
        from .states import finalize_cells

        states = finalize_cells(run)
        run.status = (
            CollectionRun.Status.PARTIAL
            if states.get("rodada_parcial_ou_interrompida")
            else CollectionRun.Status.COMPLETE
        )
        run.started_at = timezone.now()
        run.finished_at = run.started_at
        run.totals = {"jobs": 0, "pending_mappings": len(products), "estados": states}
        run.save(update_fields=["status", "started_at", "finished_at", "totals"])
    return run


@transaction.atomic
def create_discovery_run(*, product_list: ProductList, user=None, product_ids=None):
    run = CollectionRun.objects.create(
        kind=CollectionRun.Kind.DISCOVERY,
        product_list=product_list,
        started_by=user,
        status=CollectionRun.Status.QUEUED,
        idempotency_key=f"discovery:{product_list.pk}:{uuid.uuid4()}",
    )
    items = ListItem.objects.filter(
        product_list=product_list,
        active=True,
        product__active=True,
    ).select_related("product")
    if product_ids is not None:
        items = items.filter(product_id__in=set(product_ids))
    retailers = list(Retailer.objects.filter(active=True))
    from .states import initialize_cells

    initialize_cells(run, items.values_list("product_id", flat=True), [r.pk for r in retailers])
    active_discovery_ids = set(
        CollectionJob.objects.filter(
            mapping__product_id__in=items.values("product_id"),
            mapping__retailer__in=retailers,
            kind=CollectionJob.Kind.DISCOVERY,
            status__in=[
                CollectionJob.Status.QUEUED,
                CollectionJob.Status.LEASED,
                CollectionJob.Status.RETRY,
            ],
            run__status__in=[CollectionRun.Status.QUEUED, CollectionRun.Status.RUNNING],
        ).values_list("mapping_id", flat=True)
    )
    created = 0
    for item in items:
        for retailer in retailers:
            mapping, _ = Mapping.objects.get_or_create(
                product=item.product,
                retailer=retailer,
                defaults={"status": Mapping.Status.UNRESOLVED},
            )
            if mapping.status in {Mapping.Status.NOT_SOLD, Mapping.Status.REJECTED}:
                continue
            if mapping.pk in active_discovery_ids:
                continue
            key = f"{run.pk}:{mapping.pk}:discover"
            _, was_created = CollectionJob.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    "run": run,
                    "kind": CollectionJob.Kind.DISCOVERY,
                    "product": item.product,
                    "retailer": retailer,
                    "mapping": mapping,
                    "priority": 5
                    + min(3, mapping.product.priority)
                    + int(mapping.status == Mapping.Status.UNRESOLVED),
                },
            )
            created += int(was_created)
    if created == 0:
        run.status = CollectionRun.Status.COMPLETE
        run.started_at = timezone.now()
        run.finished_at = run.started_at
        run.totals = {"jobs": 0, "already_queued": len(active_discovery_ids)}
        run.save(update_fields=["status", "started_at", "finished_at", "totals"])
    return run
