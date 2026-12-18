import logging
import os
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from .auto_mapping import (
    _name_match_text,
    assess_candidate,
    confianca_master_description,
    identity_rule,
    semantic_candidate_evidence,
    strict_catalog_identity,
)
from .comparison import create_collection_run, sale_unit
from .connectors import AccessLimited, ConnectorError, get_connector
from .connectors.base import IdentityMismatch
from .connectors.tauste_feed import FeedUnavailable
from .models import (
    CollectionEvent,
    CollectionJob,
    CollectionRun,
    CurrentPrice,
    Mapping,
    PriceObservation,
    ProductEAN,
    Retailer,
    RetailerNetworkState,
)
from .normalization import (
    equivalent_brand,
    hard_match_veto,
    normalize_description,
    normalize_gtin,
    parse_measurements,
)

logger = logging.getLogger(__name__)
LEASE_MINUTES = 5
MAX_ATTEMPTS = 6


class UnstablePrice(ConnectorError):
    code = "unstable_price"
    retryable = True


def process_one_job(*, run_id=None) -> bool:
    job_id = _lease_next_job(run_id=run_id)
    if job_id is None:
        if run_id is not None:
            return False
        from .catalog_sync import process_sync_page

        return process_sync_page()
    job = CollectionJob.objects.select_related("product", "retailer", "mapping", "run").get(
        pk=job_id
    )
    try:
        from .product_specs import versions

        if job.run.totals.get("versions") != versions():
            _finish_job(
                job,
                CollectionJob.Status.DEFERRED,
                "versao_divergente",
                "Versão da rodada indisponível.",
            )
        elif not job.retailer.active:
            _finish_job(job, CollectionJob.Status.DEFERRED, "retailer_inactive", "Mercado inativo.")
        elif not job.retailer.verified:
            from pathlib import Path

            missing_feed = (
                job.retailer.connector_key == "tauste"
                and os.getenv("TAUSTE_MODE", "feed") == "feed"
                and not Path(os.getenv("TAUSTE_FEED", "/feeds/tauste-marilia.json")).is_file()
            )
            _finish_job(
                job,
                CollectionJob.Status.DEFERRED,
                "tauste_feed_missing" if missing_feed else "connector_unverified",
                "Catálogo autorizado ausente."
                if missing_feed
                else "Conector ainda não foi liberado após validação.",
            )
        elif _is_paused(job.retailer.connector_key):
            _finish_job(job, CollectionJob.Status.DEFERRED, "network_paused", "Rede pausada.")
        elif job.kind == CollectionJob.Kind.DISCOVERY:
            _discover(job)
        elif job.kind == CollectionJob.Kind.COLLECT:
            if job.run.totals.get("recheck_brand"):
                _recheck_brand(job)
            else:
                _collect(job)
        else:
            _finish_job(
                job, CollectionJob.Status.FAILED, "unknown_job", "Tipo de job desconhecido."
            )
    except FeedUnavailable as error:
        RetailerNetworkState.objects.update_or_create(
            retailer=job.retailer, defaults={"last_error": str(error)}
        )
        _finish_job(job, CollectionJob.Status.DEFERRED, error.code, str(error))
    except AccessLimited as error:
        _pause_network(job, error)
        _finish_job(job, CollectionJob.Status.DEFERRED, error.code, str(error), error.http_status)
    except ConnectorError as error:
        _handle_connector_error(job, error)
    except Exception as error:
        logger.exception("Falha inesperada no job", extra={"job_id": job.pk})
        _finish_job(job, CollectionJob.Status.FAILED, "internal_error", type(error).__name__)
    _refresh_run(job.run_id)
    return True


@transaction.atomic
def _lease_next_job(*, run_id=None) -> int | None:
    now = timezone.now()
    CollectionJob.objects.filter(
        status=CollectionJob.Status.LEASED,
        lease_until__lt=now,
        attempts__gte=MAX_ATTEMPTS,
    ).update(status=CollectionJob.Status.FAILED, lease_until=None, error_code="lease_expirado")
    CollectionJob.objects.filter(
        status=CollectionJob.Status.LEASED,
        lease_until__lt=now,
    ).update(status=CollectionJob.Status.RETRY, lease_until=None, next_attempt_at=now)
    eligible = (
        CollectionJob.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(
            status__in=[CollectionJob.Status.QUEUED, CollectionJob.Status.RETRY],
            next_attempt_at__lte=now,
        )
        .filter(
            Q(run__status=CollectionRun.Status.QUEUED) | Q(run__status=CollectionRun.Status.RUNNING)
        )
    )
    if run_id is not None:
        eligible = eligible.filter(run_id=run_id)
    from .queue_policy import prioritize, stamp_run

    job = prioritize(eligible).first()
    if job:
        run = CollectionRun.objects.select_for_update().get(pk=job.run_id)
        stamp_run(run)
    if job is None:
        return None
    job.status = CollectionJob.Status.LEASED
    job.lease_until = now + timedelta(minutes=LEASE_MINUTES)
    job.attempts += 1
    job.save(update_fields=["status", "lease_until", "attempts", "updated_at"])
    CollectionRun.objects.filter(pk=job.run_id, status=CollectionRun.Status.QUEUED).update(
        status=CollectionRun.Status.RUNNING,
        started_at=now,
    )
    return job.pk


def _discover(job: CollectionJob) -> None:
    from .catalog_service import discover

    if discover(job, get_connector(job.retailer.connector_key)) is False:
        return
    mapping = job.mapping
    if mapping and mapping.status == Mapping.Status.CONFIRMED:
        if job.run.totals.get("refresh_prices") or not _has_fresh_current_price(mapping):
            _queue_mapping_collection(job)
    _finish_job(job, CollectionJob.Status.COMPLETE, "", "")


def _queue_mapping_collection(job: CollectionJob) -> None:
    mapping = job.mapping
    if mapping is None:
        return
    CollectionJob.objects.get_or_create(
        idempotency_key=f"{job.run_id}:{mapping.pk}:collect",
        defaults={
            "run": job.run,
            "kind": CollectionJob.Kind.COLLECT,
            "product": mapping.product,
            "retailer": mapping.retailer,
            "mapping": mapping,
            "priority": 12,
        },
    )


def _has_fresh_current_price(mapping: Mapping) -> bool:
    current = CurrentPrice.objects.filter(mapping=mapping).select_related("observation").first()
    return bool(
        current
        and current.observation.status == PriceObservation.Status.SUCCESS
        and current.observation.regular_price
        and current.observation.observed_at
        >= timezone.now() - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
    )


def _confianca_detail_matches(mapping, name, brand, measure, evidence):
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
        brand=brand,
        measure=measure,
        evidence=evidence,
    )
    return assess_candidate(mapping, candidate) is not None


@transaction.atomic
def _semantic_snapshot_matches(mapping, name, brand, measure, gtin):
    """Reuse a model decision only while the validated listing remains unchanged."""
    if _name_match_text(name) != _name_match_text(mapping.catalog_name):
        return False
    if _name_match_text(brand) != _name_match_text(mapping.catalog_brand):
        return False
    candidate = SimpleNamespace(
        dismissed=False,
        product_id=mapping.product_id,
        retailer_id=mapping.retailer_id,
        generated_at=timezone.now(),
        external_id=mapping.external_id,
        external_sku=mapping.external_sku,
        product_url=mapping.product_url,
        external_gtin=gtin,
        name=name,
        brand=brand,
        measure=measure,
    )
    return semantic_candidate_evidence(mapping, candidate) is not None


def _recheck_brand(job: CollectionJob) -> None:
    mapping = job.mapping
    accepted = [["marca diferente"]]
    if job.retailer.connector_key == "confianca":
        accepted.append(
            ["marca diferente", "Produto do detalhe não coincide integralmente com o cadastro"]
        )
    if (
        not mapping
        or mapping.status != Mapping.Status.DIVERGENT
        or mapping.evidence.get("divergence") not in accepted
        or not mapping.external_id
        or not mapping.observations.filter(
            status=PriceObservation.Status.SUCCESS, product_url=mapping.product_url
        ).exists()
    ):
        _finish_job(job, CollectionJob.Status.DEFERRED, "not_eligible", "Requer revisão.")
        return
    quote = get_connector(job.retailer.connector_key).collect_by_key(job.retailer, mapping)
    if (
        quote.external_id != mapping.external_id
        or quote.product_url != mapping.product_url
        or quote.name != mapping.catalog_name
        or not equivalent_brand(job.product.brand, quote.brand, job.product.description, quote.name)
    ):
        _finish_job(job, CollectionJob.Status.DEFERRED, "identity_mismatch", "Requer revisão.")
        return
    with transaction.atomic():
        locked = Mapping.objects.select_for_update().get(pk=mapping.pk)
        if locked.updated_at != mapping.updated_at:
            _finish_job(job, CollectionJob.Status.DEFERRED, "mapping_changed", "Vínculo alterado.")
            return
        locked.status = Mapping.Status.CONFIRMED
        locked.evidence["brand_recheck"] = {
            "old": locked.evidence.pop("divergence"),
            "brand": quote.brand,
            "run": job.run_id,
        }
        locked.save(update_fields=["status", "evidence", "updated_at"])
        job.mapping = locked
        _collect(job, verified_quote=quote)
        if not PriceObservation.objects.filter(
            run=job.run, mapping=locked, status=PriceObservation.Status.SUCCESS
        ).exists():
            raise ConnectorError("A revalidação não confirmou o preço.")


def preserve_confirmed(mapping, reason: str, job) -> bool:
    if mapping.status != Mapping.Status.CONFIRMED:
        return False
    evidence = {
        "motivo": reason,
        "rodada": job.run_id,
        "data": timezone.now().isoformat(),
        "versoes": job.run.totals.get("versions", {}),
    }
    mapping.evidence = {**mapping.evidence, "revalidacao_pendente": evidence}
    mapping.save(update_fields=["evidence", "updated_at"])
    _finish_job(job, CollectionJob.Status.DEFERRED, "revalidacao_pendente", reason)
    return True


def _collect(job: CollectionJob, *, verified_quote=None) -> None:
    mapping = job.mapping
    if mapping is None or mapping.status != Mapping.Status.CONFIRMED:
        _finish_job(
            job,
            CollectionJob.Status.DEFERRED,
            "mapping_unconfirmed",
            "Coleta exige mapeamento confirmado.",
        )
        return
    catalog_name = mapping.catalog_name
    if parse_measurements(catalog_name)["amount"] is None and mapping.catalog_measure:
        catalog_name = f"{catalog_name} {mapping.catalog_measure}"
    semantic = mapping.evidence.get("auto_match", {}).get("rule") == "llama_semantic_match"
    name_brand_quantity = (
        mapping.evidence.get("auto_match", {}).get("rule") == "nome_marca_quantidade"
    )
    equivalent = (
        mapping.equivalence != Mapping.Equivalence.EXACT and mapping.method == Mapping.Method.MANUAL
    )
    structured = mapping.evidence.get("auto_match", {}).get("structured_v2") is True
    if structured:
        from .auto_mapping import structured_snapshot_matches

        catalog_matches = structured_snapshot_matches(
            mapping, mapping.catalog_name, mapping.catalog_brand, mapping.catalog_measure
        )
    elif equivalent:
        catalog_matches = bool(mapping.catalog_name and mapping.external_id)
    elif name_brand_quantity:
        catalog_matches = bool(mapping.catalog_name and mapping.external_id)
    elif semantic:
        catalog_matches = _semantic_snapshot_matches(
            mapping,
            mapping.catalog_name,
            mapping.catalog_brand,
            mapping.catalog_measure,
            mapping.external_gtin,
        )
    elif job.retailer.connector_key == "confianca":
        catalog_matches = _confianca_detail_matches(
            mapping,
            mapping.catalog_name,
            mapping.catalog_brand,
            mapping.catalog_measure,
            mapping.evidence.get("candidate_evidence", {}),
        )
    else:
        catalog_matches = strict_catalog_identity(job.product.description, catalog_name)
    if not catalog_matches:
        if preserve_confirmed(mapping, "identidade_divergente", job):
            return
        CurrentPrice.objects.filter(mapping=mapping).delete()
        mapping.status = Mapping.Status.DIVERGENT
        mapping.evidence = {
            **mapping.evidence,
            "strict_identity_check": {
                "checked_at": timezone.now().isoformat(),
                "reason": "Nome ou apresentação do vínculo diverge do cadastro.",
            },
        }
        mapping.save(update_fields=["status", "evidence", "updated_at"])
        _finish_job(
            job,
            CollectionJob.Status.COMPLETE,
            "identity_mismatch",
            "Vínculo divergente. Revalidação registrada.",
        )
        return
    connector = get_connector(job.retailer.connector_key)
    quote = verified_quote or connector.collect_by_key(job.retailer, mapping)
    captured_at = (
        datetime.fromisoformat(quote.evidence["observed_at"])
        if quote.evidence.get("source") == "tauste-marilia-feed"
        else timezone.now()
    )
    previous = CurrentPrice.objects.filter(mapping=mapping).select_related("observation").first()
    vetoes = [
        issue
        for issue in hard_match_veto(
            {
                "description": (
                    confianca_master_description(job.product.description)
                    if job.retailer.connector_key == "confianca"
                    else job.product.description
                ),
                "brand": job.product.brand,
            },
            {"name": quote.name, "brand": quote.brand, "measure": quote.measure},
        )
    ]
    if equivalent:
        vetoes = []
    identity_name = quote.name
    if (
        parse_measurements(identity_name)["amount"] is None
        and quote.measure
        and quote.sale_unit != "kg"
    ):
        identity_name = f"{identity_name} {quote.measure}"
    if structured:
        detail_matches = structured_snapshot_matches(
            mapping, quote.name, quote.brand, quote.measure
        )
        if detail_matches:
            vetoes = []
    elif equivalent:
        detail_matches = normalize_description(mapping.catalog_name) == normalize_description(
            quote.name
        )
    elif semantic:
        detail_matches = _semantic_snapshot_matches(
            mapping, quote.name, quote.brand, quote.measure, quote.external_gtin
        )
    elif job.retailer.connector_key == "confianca":
        detail_matches = _confianca_detail_matches(
            mapping,
            quote.name,
            quote.brand,
            quote.measure,
            {**mapping.evidence.get("candidate_evidence", {}), **quote.evidence},
        )
    else:
        detail_matches = strict_catalog_identity(job.product.description, identity_name)
    if not detail_matches:
        vetoes.append("Produto do detalhe não coincide integralmente com o cadastro")
    if mapping.method == Mapping.Method.GTIN and not normalize_gtin(quote.external_gtin):
        raise ConnectorError("O detalhe não confirmou o GTIN da busca.")
    if mapping.external_id and mapping.external_id != quote.external_id:
        vetoes.append("ID externo diferente")
    if mapping.external_sku and mapping.external_sku != quote.external_sku:
        vetoes.append("SKU diferente")
    observed = normalize_gtin(quote.external_gtin)
    if observed and mapping.external_gtin and observed != normalize_gtin(mapping.external_gtin):
        vetoes.append("GTIN diferente")
    if (
        observed
        and job.product.eans.exists()
        and not job.product.eans.filter(gtin14=observed).exists()
        and (
            mapping.method == Mapping.Method.GTIN
            or not mapping.external_gtin
            or observed != normalize_gtin(mapping.external_gtin)
            or ProductEAN.objects.filter(gtin14=observed)
            .exclude(product_id=job.product_id)
            .exists()
        )
    ):
        vetoes.append("GTIN incompatível com o ERP")
    if mapping.catalog_name:
        same_gtin = bool(
            observed and mapping.external_gtin and observed == normalize_gtin(mapping.external_gtin)
        )
        if (
            identity_rule(
                mapping,
                _name_match_text(mapping.catalog_name),
                _name_match_text(quote.name),
                same_gtin,
            )
            is None
        ):
            vetoes.append("Descrição do catálogo mudou")
    if vetoes:
        if quote.name == mapping.catalog_name and preserve_confirmed(
            mapping, "identidade_divergente", job
        ):
            return
        CurrentPrice.objects.filter(mapping=mapping).delete()
        mapping.status = Mapping.Status.DIVERGENT
        mapping.evidence = {
            **mapping.evidence,
            "divergence": vetoes,
            "checked_at": timezone.now().isoformat(),
        }
        mapping.save(update_fields=["status", "evidence", "updated_at"])
        PriceObservation.objects.create(
            mapping=mapping,
            run=job.run,
            regular_price=None,
            catalog_name=quote.name[:300],
            product_url=quote.product_url,
            status=PriceObservation.Status.DIVERGENT,
            error_code="identity_mismatch",
            error_message="; ".join(vetoes)[:500],
        )
        _finish_job(
            job,
            CollectionJob.Status.COMPLETE,
            "identity_mismatch",
            "Mapeamento divergente; revalidação registrada.",
        )
        return
    if quote.availability == "indisponivel" and (
        not isinstance(quote.regular_price, Decimal) or quote.regular_price <= 0
    ):
        CurrentPrice.objects.filter(mapping=mapping).delete()
        PriceObservation.objects.create(
            mapping=mapping,
            run=job.run,
            status=PriceObservation.Status.EMPTY,
            availability=quote.availability,
            catalog_name=quote.name[:300],
            product_url=quote.product_url,
        )
        _finish_job(
            job, CollectionJob.Status.COMPLETE, "unavailable", "Produto indisponível no momento."
        )
        return
    if not isinstance(quote.regular_price, Decimal) or quote.regular_price <= 0:
        raise ConnectorError("O conector não retornou preço regular positivo.")
    if previous:
        last = previous.observation
        if captured_at <= last.observed_at:
            _finish_job(job, CollectionJob.Status.COMPLETE, "unchanged", "Fonte sem atualização.")
            return
        if (
            last.sale_unit
            and quote.sale_unit
            and sale_unit(last.sale_unit) != sale_unit(quote.sale_unit)
        ):
            raise IdentityMismatch("Unidade de venda alterada")
        if abs(quote.regular_price - last.regular_price) >= last.regular_price * Decimal("0.40"):
            if quote.evidence.get("source") == "tauste-marilia-feed":
                pending = mapping.evidence.get("pending_feed_price", {})
                if pending.get("value") != str(
                    quote.regular_price
                ) or captured_at <= datetime.fromisoformat(pending["at"]):
                    if pending.get("value") != str(quote.regular_price):
                        mapping.evidence["pending_feed_price"] = {
                            "value": str(quote.regular_price),
                            "at": captured_at.isoformat(),
                        }
                        mapping.save(update_fields=["evidence", "updated_at"])
                    _finish_job(
                        job,
                        CollectionJob.Status.DEFERRED,
                        "feed_confirmation",
                        "Aguardando nova edição do catálogo para confirmar o preço.",
                    )
                    return
            second = connector.collect_by_key(job.retailer, mapping)
            if any(
                getattr(second, k) != getattr(quote, k)
                for k in (
                    "regular_price",
                    "promotional_price",
                    "club_price",
                    "quantity_offer",
                    "sale_unit",
                    "availability",
                    "name",
                    "external_id",
                    "external_sku",
                    "external_gtin",
                    "measure",
                    "brand",
                )
            ):
                raise UnstablePrice("Variação de preço sem confirmação na segunda leitura")
    observation = PriceObservation(
        observed_at=captured_at,
        mapping=mapping,
        run=job.run,
        regular_price=quote.regular_price,
        promotional_price=quote.promotional_price,
        club_price=quote.club_price,
        quantity_offer=list(quote.quantity_offer),
        sale_unit=quote.sale_unit,
        availability=quote.availability,
        catalog_name=quote.name[:300],
        product_url=quote.product_url,
        status=PriceObservation.Status.SUCCESS,
    )
    observation.full_clean()
    observation.save()
    current, _ = CurrentPrice.objects.update_or_create(
        mapping=mapping,
        defaults={"observation": observation, "updated_at": timezone.now()},
    )
    current.full_clean()
    if job.retailer.connector_key == "pompeia" and quote.evidence.get("barcode"):
        mapping.evidence["candidate_evidence"] = {
            **mapping.evidence.get("candidate_evidence", {}),
            "barcode": quote.evidence["barcode"],
        }
    mapping.evidence.pop("pending_feed_price", None)
    mapping.last_validated_at = timezone.now()
    mapping.evidence = {
        **mapping.evidence,
        "last_collection": quote.evidence,
    }
    mapping.save(update_fields=["last_validated_at", "evidence", "updated_at"])
    state, _ = RetailerNetworkState.objects.get_or_create(retailer=job.retailer)
    state.last_success_at = timezone.now()
    state.last_error = ""
    state.last_http_status = 200
    state.paused_until = None
    state.save()
    if quote.availability == "indisponivel":
        _finish_job(
            job,
            CollectionJob.Status.COMPLETE,
            "unavailable_price_captured",
            "Preço listado registrado; produto indisponível no momento.",
        )
    else:
        _finish_job(job, CollectionJob.Status.COMPLETE, "", "")


def _handle_connector_error(job: CollectionJob, error: ConnectorError) -> None:
    if error.retryable and job.attempts < MAX_ATTEMPTS:
        delay = min(15 * (2 ** max(job.attempts - 1, 0)), 21600)
        job.status = CollectionJob.Status.RETRY
        job.next_attempt_at = timezone.now() + timedelta(seconds=delay)
        job.lease_until = None
        job.error_code = error.code
        job.error_message = str(error)[:500]
        job.save(
            update_fields=[
                "status",
                "next_attempt_at",
                "lease_until",
                "error_code",
                "error_message",
                "updated_at",
            ]
        )
        CollectionEvent.objects.create(
            retailer=job.retailer,
            run=job.run,
            job=job,
            stage="retentativa_agendada",
            message=f"Nova tentativa em {delay} segundos: {str(error)[:350]}",
            http_status=error.http_status,
        )
        return
    if (
        job.kind == CollectionJob.Kind.COLLECT
        and job.mapping
        and job.mapping.status == Mapping.Status.CONFIRMED
        and error.code in {"identity_mismatch", "not_found"}
    ):
        mapping = job.mapping
        if preserve_confirmed(mapping, error.code, job):
            return
        CurrentPrice.objects.filter(mapping=mapping).delete()
        mapping.status = Mapping.Status.DIVERGENT
        mapping.evidence = {
            **mapping.evidence,
            "collection_failure": {
                "code": error.code,
                "message": str(error)[:500],
                "detected_at": timezone.now().isoformat(),
            },
        }
        mapping.save(update_fields=["status", "evidence", "updated_at"])
    _finish_job(job, CollectionJob.Status.FAILED, error.code, str(error), error.http_status)


def _finish_job(job, status_value, error_code, message, http_status=None) -> None:
    job.status = status_value
    job.lease_until = None
    job.error_code = error_code[:60]
    job.error_message = message[:500]
    job.http_status = http_status
    job.save(
        update_fields=[
            "status",
            "lease_until",
            "error_code",
            "error_message",
            "http_status",
            "updated_at",
        ]
    )
    if message:
        CollectionEvent.objects.create(
            retailer=job.retailer,
            run=job.run,
            job=job,
            stage=error_code or "job_concluido",
            message=message[:500],
            http_status=http_status,
        )


def _pause_network(job, error) -> None:
    now = timezone.now()
    duration = timedelta(minutes=30 if error.http_status == 429 else 360)
    retailers = Retailer.objects.filter(connector_key=job.retailer.connector_key)
    for retailer in retailers:
        state, _ = RetailerNetworkState.objects.get_or_create(retailer=retailer)
        state.last_http_status = error.http_status
        state.last_error = str(error)[:500]
        state.paused_until = now + duration
        state.save()
    CollectionEvent.objects.create(
        retailer=job.retailer,
        run=job.run,
        job=job,
        stage="rede_pausada",
        message="A rede foi pausada após resposta de acesso limitado.",
        http_status=error.http_status,
    )


def _is_paused(connector_key: str) -> bool:
    return RetailerNetworkState.objects.filter(
        retailer__connector_key=connector_key,
        paused_until__gt=timezone.now(),
    ).exists()


@transaction.atomic
def _refresh_run(run_id: int) -> None:
    run = CollectionRun.objects.select_for_update().get(pk=run_id)
    if run.finished_at:
        return
    jobs = run.jobs.order_by()
    pending = jobs.filter(
        status__in=[
            CollectionJob.Status.QUEUED,
            CollectionJob.Status.LEASED,
            CollectionJob.Status.RETRY,
        ]
    ).exists()
    if pending:
        if run.status != CollectionRun.Status.RUNNING:
            run.status = CollectionRun.Status.RUNNING
            run.save(update_fields=["status"])
        return
    totals = {
        **run.totals,
        "cached_only": run.totals.get("cached_only", False),
        "refresh_prices": run.totals.get("refresh_prices", False),
        "jobs": jobs.count(),
        "concluidos": jobs.filter(status=CollectionJob.Status.COMPLETE).count(),
        "falhas": jobs.filter(status=CollectionJob.Status.FAILED).count(),
        "adiados": jobs.filter(status=CollectionJob.Status.DEFERRED).count(),
        "retentativas": jobs.filter(status=CollectionJob.Status.RETRY).count(),
    }
    grouped = {}
    for slug, status, count in jobs.values_list("retailer__slug", "status").annotate(n=Count("id")):
        row = grouped.setdefault(slug, {"total": 0, "concluidos": 0, "falhas": 0, "adiados": 0})
        row["total"] += count
        if status == CollectionJob.Status.COMPLETE:
            row["concluidos"] += count
        elif status == CollectionJob.Status.FAILED:
            row["falhas"] += count
        elif status == CollectionJob.Status.DEFERRED:
            row["adiados"] += count
    run.totals = totals
    run.coverage_by_retailer = grouped
    update_fields = ["totals", "coverage_by_retailer"]
    from .states import finalize_cells

    totals["estados"] = finalize_cells(run)
    run.totals = totals
    paused = _is_paused_for_run(run)
    if paused:
        run.status = CollectionRun.Status.PAUSED
    elif (
        totals["falhas"]
        or totals["adiados"]
        or totals["estados"].get("rodada_parcial_ou_interrompida")
    ):
        run.status = CollectionRun.Status.PARTIAL
    else:
        run.status = CollectionRun.Status.COMPLETE
    run.finished_at = timezone.now()
    update_fields.extend(["status", "finished_at"])
    run.save(update_fields=update_fields)


def _is_paused_for_run(run) -> bool:
    slugs = (
        run.jobs.filter(status=CollectionJob.Status.DEFERRED, error_code="access_limited")
        .values_list("retailer__connector_key", flat=True)
        .distinct()
    )
    return any(_is_paused(slug) for slug in slugs)


def schedule_daily_collection(now=None, mode="full") -> CollectionRun:
    now = now or timezone.localtime()
    key = f"daily:{now:%Y-%m-%d:%H%M}"
    return create_collection_run(
        product_list=None,
        kind=CollectionRun.Kind.SCHEDULED,
        idempotency_key=key,
        mode=mode,
    )
