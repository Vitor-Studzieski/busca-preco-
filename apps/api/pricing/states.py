from collections import Counter

from django.utils import timezone

from .comparison import comparable_observation, unavailable_price_observation
from .models import CellState, CollectionJob, Mapping, MappingCandidate, MatchAttempt


def resolve_cell(mapping, jobs=(), *, run=None, candidates=None):
    jobs = list(jobs)
    codes = {job.error_code for job in jobs if job.error_code}
    observation = comparable_observation(mapping) if mapping else None
    if observation and (run is None or observation.run_id == run.pk):
        return CellState.State.PRICE, "preco_vigente", {}, observation
    unavailable = unavailable_price_observation(mapping) if mapping else None
    if unavailable and (run is None or unavailable.run_id == run.pk):
        return CellState.State.UNAVAILABLE, "detalhe_indisponivel", {}, None
    if "identity_mismatch" in codes:
        return CellState.State.IDENTITY, "identity_mismatch", {}, None
    if codes & {"connector_unverified", "retailer_inactive"}:
        return CellState.State.UNVERIFIED, "connector_unverified", {}, None
    if codes & {"tauste_feed_missing", "format_changed"}:
        return CellState.State.SOURCE, "fonte_indisponivel", {}, None
    if codes & {"access_limited", "network_unavailable", "timeout", "network_paused"}:
        return CellState.State.NETWORK, "falha_rede", {}, None
    if mapping and mapping.status == Mapping.Status.NOT_SOLD and mapping.evidence.get("not_sold"):
        return CellState.State.NOT_SOLD, "decisao_humana", {}, None
    if not jobs and run is not None:
        return CellState.State.PARTIAL, "sem_job_na_rodada", {}, None
    if mapping and mapping.status == Mapping.Status.CONFIRMED:
        return CellState.State.PARTIAL, "coleta_sem_preco_vigente", {}, None
    candidates = (
        candidates
        if candidates is not None
        else (
            list(
                MappingCandidate.objects.filter(
                    product_id=mapping.product_id, retailer_id=mapping.retailer_id, dismissed=False
                ).values("id", "name", "vetoes")[:30]
            )
            if mapping
            else []
        )
    )
    eligible = [candidate for candidate in candidates if not candidate["vetoes"]]
    evidence = {"candidates": candidates}
    if len(eligible) > 1:
        return CellState.State.AMBIGUOUS, "multiplos_candidatos", evidence, None
    if eligible:
        return CellState.State.CANDIDATE, "revisar_candidato", evidence, None
    if candidates:
        return CellState.State.REJECTED, "vetos", evidence, None
    if run and run.totals.get("cached_only"):
        return CellState.State.PARTIAL, "indice_sem_correspondencia", {}, None
    if any(
        job.status in {CollectionJob.Status.FAILED, CollectionJob.Status.DEFERRED} for job in jobs
    ):
        return CellState.State.PARTIAL, next(iter(codes), "job_interrompido"), {}, None
    if not jobs:
        return CellState.State.PARTIAL, "sem_job_na_rodada", {}, None
    return CellState.State.EMPTY, "sem_resultado", {}, None


def initialize_cells(run, product_ids, retailer_ids):
    product_ids, retailer_ids = set(product_ids), set(retailer_ids)
    CellState.objects.bulk_create(
        [
            CellState(
                run=run,
                product_id=product_id,
                retailer_id=retailer_id,
                state=CellState.State.PARTIAL,
                reason_code="aguardando_rodada",
            )
            for product_id in product_ids
            for retailer_id in retailer_ids
        ],
        ignore_conflicts=True,
        batch_size=1000,
    )


def finalize_cells(run):
    jobs = list(run.jobs.select_related("mapping").order_by("created_at"))
    pairs = {}
    for job in jobs:
        pairs.setdefault((job.product_id, job.retailer_id), []).append(job)
    for product_id, retailer_id in run.cell_states.values_list("product_id", "retailer_id"):
        pairs.setdefault((product_id, retailer_id), [])
    mappings = {
        (mapping.product_id, mapping.retailer_id): mapping
        for mapping in Mapping.objects.filter(
            product_id__in={key[0] for key in pairs},
            retailer_id__in={key[1] for key in pairs},
        ).select_related("product", "retailer", "current_price__observation")
    }
    counts = Counter()
    candidates = {}
    for attempt in MatchAttempt.objects.filter(run=run).order_by("created_at"):
        candidates[(attempt.product_id, attempt.retailer_id)] = attempt
    cells = []
    for (product_id, retailer_id), pair_jobs in pairs.items():
        attempt = candidates.get((product_id, retailer_id))
        state, reason, evidence, observation = resolve_cell(
            mappings.get((product_id, retailer_id)),
            pair_jobs,
            run=run,
            candidates=attempt.top_candidates if attempt else [],
        )
        if attempt and attempt.metrics.get("paginas_pendentes") and state != CellState.State.PRICE:
            state, reason = CellState.State.PARTIAL, "paginas_pendentes"
            evidence = {**evidence, "consultas": attempt.metrics.get("query_metrics", [])}
        cells.append(
            CellState(
                run=run,
                product_id=product_id,
                retailer_id=retailer_id,
                state=state,
                reason_code=reason,
                evidence=evidence,
                price_observation=observation,
                updated_at=timezone.now(),
            )
        )
        counts[state] += 1
    CellState.objects.bulk_create(
        cells,
        update_conflicts=True,
        unique_fields=["run", "product", "retailer"],
        update_fields=["state", "reason_code", "evidence", "price_observation", "updated_at"],
        batch_size=500,
    )
    return dict(counts)
