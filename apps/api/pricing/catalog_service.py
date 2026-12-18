from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.utils import timezone

from .auto_mapping import assess_candidate, confirm_automatically, structured_assessment
from .catalog_engine import index_candidate, index_page, match_product
from .connectors import AccessLimited, Candidate, ConnectorError, get_connector
from .directed_search import search_terms
from .models import (
    CellState,
    CollectionEvent,
    CollectionJob,
    Mapping,
    MappingCandidate,
    MatchAttempt,
    ProductEAN,
)


def request_count(connector):
    count = getattr(getattr(connector, "http", None), "request_count", 0)
    return count if isinstance(count, int) else 0


def search_pages(connector, retailer, term: str, *, start: int = 1, count: int | None = None):
    budget = count or getattr(settings, "CATALOG_SEARCH_PAGE_BUDGET", 2)
    if retailer.connector_key == "lider" and hasattr(connector, "catalog_search_page"):
        from .connectors.retailers import LIDER_SEARCH_PAGE_SIZE

        for page in range(start, start + budget):
            items = connector.catalog_search_page(retailer, term, page)
            more = len(items) >= LIDER_SEARCH_PAGE_SIZE
            yield items, more
            if not more:
                return
    elif retailer.connector_key == "atacadao" and hasattr(connector, "_search"):
        for page in range(start - 1, start - 1 + budget):
            config, response, edges = connector._search(retailer, term, 50, after=page * 50)
            items = connector.parse_search(config, edges, term, None)
            total = response.get("products", {}).get("pageInfo", {}).get("totalCount")
            more = len(edges) == 50 and (not isinstance(total, int) or (page + 1) * 50 < total)
            yield items, more
            if not more:
                return
    else:
        items = connector.search_candidates(
            retailer, term, limit=None if retailer.connector_key == "pompeia" else 50
        )
        yield items, False


def enrich_reference(mapping):
    if mapping.status != Mapping.Status.CONFIRMED:
        return
    gtin = mapping.external_gtin
    from .normalization import normalize_gtin

    gtin = normalize_gtin(gtin)
    if not gtin:
        return
    existing = ProductEAN.objects.filter(gtin14=gtin).first()
    if existing and existing.product_id != mapping.product_id:
        return
    ProductEAN.objects.get_or_create(
        gtin14=gtin,
        defaults={
            "product": mapping.product,
            "source": mapping.retailer.connector_key + "_catalogo",
        },
    )


def discover(job, connector=None):
    mapping = job.mapping
    if not mapping or mapping.status in {Mapping.Status.NOT_SOLD, Mapping.Status.REJECTED}:
        return
    if mapping.status == Mapping.Status.CONFIRMED:
        enrich_reference(mapping)
        return
    connector = connector or get_connector(job.retailer.connector_key)
    queries = []
    query_metrics = []
    layer, item, ranked = match_product(job.product, job.retailer)
    existing_cell = CellState.objects.filter(
        run=job.run, product=job.product, retailer=job.retailer
    ).first()
    prior_cursor = existing_cell.evidence.get("cursor") if existing_cell else None
    if prior_cursor:
        query_metrics = prior_cursor.get("history", [])
        queries = list(dict.fromkeys(r["term"] for r in query_metrics))
    has_relevant_candidates = any(
        entry.product_url and not result["vetoes"] and result["score"] >= 85
        for entry, result in ranked[:5]
    )
    if (
        not has_relevant_candidates
        and not job.run.totals.get("cached_only")
        and job.retailer.connector_key != "confianca"
    ):
        cell, _ = CellState.objects.get_or_create(
            run=job.run,
            product=job.product,
            retailer=job.retailer,
            defaults={"state": CellState.State.PARTIAL, "reason_code": "aguardando_rodada"},
        )
        cursor = cell.evidence.get("cursor") or {
            "terms": search_terms(job.product, job.retailer.connector_key),
            "index": 0,
            "page": 1,
            "history": [],
        }
        cursor["terms"] = cursor["terms"][:6]
        query_metrics = cursor["history"]
        budget = max(
            1,
            int(
                job.retailer.public_config.get(
                    "search_page_budget", settings.CATALOG_SEARCH_PAGE_BUDGET
                )
            ),
        )
        for _ in range(budget):
            if cursor["index"] >= len(cursor["terms"]):
                break
            term = cursor["terms"][cursor["index"]]
            page = cursor["page"]
            before = request_count(connector)
            try:
                results, more = next(
                    search_pages(connector, job.retailer, term, start=page, count=1)
                )
            except ConnectorError as error:
                MatchAttempt.objects.create(
                    product=job.product,
                    retailer=job.retailer,
                    run=job.run,
                    queries_executed=[r["term"] for r in query_metrics] + [term],
                    reason_code=error.code,
                    metrics={
                        "http_status": error.http_status,
                        "error": str(error)[:500],
                        "page": page,
                        "query_metrics": query_metrics,
                    },
                )
                raise
            index_page(job.retailer, results)
            signature = sorted({r.external_id for r in results})
            repeated = bool(
                more and page > 1 and signature and signature == cursor.get("signature")
            )
            query_metrics.append(
                {
                    "term": term,
                    "page": page,
                    "results": len(results),
                    "http_requests": request_count(connector) - before,
                    "repeated": repeated,
                }
            )
            if more and not repeated and page < 2:
                cursor.update(page=page + 1, signature=signature)
            else:
                if more and not repeated:
                    query_metrics[-1]["limitada"] = True
                cursor.update(index=cursor["index"] + 1, page=1, signature=[])
            cell.evidence = {"cursor": cursor}
            cell.reason_code = "paginas_pendentes"
            cell.save(update_fields=["evidence", "reason_code", "updated_at"])
            layer, item, ranked = match_product(job.product, job.retailer)
            if (
                item
                and not MappingCandidate.objects.filter(
                    product=job.product,
                    retailer=job.retailer,
                    external_id=item.external_id,
                    dismissed=True,
                ).exists()
            ):
                probe = SimpleNamespace(
                    product_id=job.product_id,
                    retailer_id=job.retailer_id,
                    external_id=item.external_id,
                    external_sku=item.external_sku,
                    external_gtin=item.external_gtin,
                    name=item.name,
                    brand=item.brand,
                    measure=f"{item.measure_value}{item.measure_unit}"
                    if item.measure_value
                    else "",
                    product_url=item.product_url,
                    evidence=item.evidence,
                    observed_price=item.search_price_hint,
                    dismissed=False,
                    generated_at=timezone.now(),
                )
                if assess_candidate(mapping, probe):
                    break
            item = None
        queries = list(dict.fromkeys(r["term"] for r in query_metrics))
        if not item and cursor["index"] < len(cursor["terms"]):
            job.status = CollectionJob.Status.QUEUED
            job.attempts = 0
            job.lease_until = None
            job.next_attempt_at = timezone.now()
            job.save(
                update_fields=["status", "attempts", "lease_until", "next_attempt_at", "updated_at"]
            )
            return False
    enriched = False
    for position, (entry, evaluation) in enumerate(ranked[:5]):
        if entry.source == "html" and entry.last_seen_at > timezone.now() - timedelta(hours=24):
            continue
        if job.run.totals.get("cached_only"):
            break
        if (
            not (
                entry.evidence.get("provisional")
                or (
                    position < 3
                    and not evaluation["complete"]
                    and job.retailer.connector_key in {"lider", "pompeia", "confianca", "atacadao"}
                    and entry.source != "html"
                )
            )
            or not entry.product_url
            or evaluation["vetoes"]
            or evaluation["score"] < 70
        ):
            continue
        try:
            if job.retailer.connector_key in {"lider", "pompeia"}:
                detail = connector.candidate_from_url(job.retailer, entry.product_url)
            else:
                key = SimpleNamespace(
                    external_id=entry.external_id,
                    external_sku=entry.external_sku,
                    external_gtin=entry.external_gtin,
                    product_url=entry.product_url,
                    catalog_name=entry.name,
                    evidence={},
                )
                quote = connector.collect_by_key(job.retailer, key)
                detail = Candidate(
                    quote.external_id,
                    quote.external_sku,
                    quote.external_gtin,
                    quote.name,
                    quote.brand,
                    quote.measure,
                    quote.product_url,
                    quote.regular_price,
                    quote.evidence,
                )
            if detail.external_id != entry.external_id or detail.product_url != entry.product_url:
                continue
            if entry.evidence.get("image_url"):
                detail.evidence.setdefault("image_url", entry.evidence["image_url"])
            index_candidate(job.retailer, detail, source="html")
            enriched = True
        except AccessLimited:
            raise
        except ConnectorError:
            continue
    if enriched:
        layer, item, ranked = match_product(job.product, job.retailer)
    arbitration = None
    if item is None and ranked:
        import os

        import httpx

        from .decision_policy import arbitrate

        endpoint = os.getenv("BUSCA_LLM_URL")
        if endpoint and os.getenv("BUSCA_ARBITRO_ATIVO") == "1":
            approved = [
                entry.external_id
                for entry, evaluation in ranked[:5]
                if evaluation["complete"]
                and evaluation["identity_equal"]
                and not evaluation["vetoes"]
                and evaluation["score"] >= 92
            ]
            choices = [
                {
                    "id": entry.external_id,
                    "name": entry.name,
                    "brand": entry.brand,
                    "gtins": [entry.external_gtin] if entry.external_gtin else [],
                    "rules_approved": bool(len(approved) == 1 and entry.external_id == approved[0]),
                }
                for entry, evaluation in ranked[:5]
            ]
            try:
                arbitration = arbitrate(
                    endpoint,
                    os.getenv("BUSCA_LLM_MODEL", "llama"),
                    {
                        "name": job.product.description,
                        "brand": job.product.brand,
                        "gtins": list(job.product.eans.values_list("gtin14", flat=True)),
                    },
                    choices,
                )
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                arbitration = {"automatico": False, "erro": "arbitro_indisponivel"}
            if arbitration and arbitration.get("automatico") and len(approved) == 1:
                if arbitration.get("escolha_id") == approved[0]:
                    item = next(entry for entry, _ in ranked if entry.external_id == approved[0])
                    layer = "L"
    top = []
    selected = None
    for entry, evaluation in ranked:
        top.append(
            {"id": entry.external_id, "name": entry.name, "url": entry.product_url, **evaluation}
        )
        candidate, _ = MappingCandidate.objects.update_or_create(
            product=job.product,
            retailer=job.retailer,
            external_id=entry.external_id,
            product_url=entry.product_url,
            defaults={
                "external_sku": entry.external_sku,
                "external_gtin": entry.external_gtin,
                "name": entry.name,
                "brand": entry.brand,
                "score": evaluation["score"],
                "observed_price": entry.search_price_hint,
                "measure": (
                    f"{entry.pack_quantity}x{entry.measure_value}{entry.measure_unit}"
                    if entry.measure_value is not None
                    else ""
                ),
                "vetoes": evaluation["vetoes"],
                "reasons": [
                    "Em comum: " + ", ".join(evaluation["common"]),
                    "Divergentes: " + ", ".join(evaluation["different"]),
                    f"Camada {layer}",
                    *[f"{key} {value}" for key, value in evaluation["spec_verdicts"].items()],
                ],
                "evidence": entry.evidence,
                "generated_at": timezone.now(),
            },
        )
        if item and entry.pk == item.pk and not candidate.dismissed:
            selected = candidate
    attempt = MatchAttempt.objects.create(
        product=job.product,
        retailer=job.retailer,
        run=job.run,
        queries_executed=queries,
        candidates_considered=len(ranked),
        top_candidates=top,
        vetoes=[entry for entry in top if entry["vetoes"]],
        decision_layer=layer,
        reason_code="revisao"
        if ranked
        else (
            "busca_limitada"
            if any(row.get("limitada") for row in query_metrics)
            else "sem_resultado"
        ),
        metrics={
            "queries": len(queries),
            "candidates_unique": len(ranked),
            "query_metrics": query_metrics,
            "paginas_pendentes": any(
                row.get("limited") or row.get("limitada") or row.get("repeated")
                for row in query_metrics
            ),
            "http_requests": sum(row["http_requests"] for row in query_metrics),
            "arbitragem": arbitration,
            "versions": job.run.totals.get("versions", {}),
        },
    )
    mapping.refresh_from_db()
    if mapping.status in {Mapping.Status.NOT_SOLD, Mapping.Status.REJECTED}:
        return
    if selected and mapping.status != Mapping.Status.CONFIRMED:
        evaluation = next(result for entry, result in ranked if entry.pk == item.pk)
        assessment = structured_assessment(
            mapping, selected, evaluation, layer
        ) or assess_candidate(mapping, selected)
        if assessment and confirm_automatically(mapping, selected, assessment=assessment):
            attempt.reason_code = "confirmado"
            attempt.save(update_fields=["reason_code"])
            mapping.catalog_item = item
            mapping.decision_layer = layer
            mapping.rules_applied = next(
                evaluation for entry, evaluation in ranked if entry.pk == item.pk
            )
            mapping.save(update_fields=["catalog_item", "decision_layer", "rules_applied"])
            enrich_reference(mapping)
    elif ranked and mapping.status != Mapping.Status.CONFIRMED:
        mapping.status = Mapping.Status.CANDIDATE
        mapping.save(update_fields=["status", "updated_at"])
    CollectionEvent.objects.create(
        retailer=job.retailer,
        run=job.run,
        job=job,
        stage="descoberta_concluida",
        message=f"{len(ranked)} candidato(s), {len(queries)} consulta(s), camada {layer}.",
    )
