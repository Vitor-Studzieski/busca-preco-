import uuid
from collections import defaultdict
from copy import copy

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pricing.audit import record_audit
from pricing.auto_mapping import (
    AUTO_MATCH_CANDIDATE_MAX_AGE,
    _name_match_text,
    _safe_llm_semantic_match,
    assess_candidate,
    confirm_automatically,
    find_unique_candidate,
    persist_llm_suggestion,
    refresh_confirmed_automatically,
    suggest_llm_candidate,
)
from pricing.connectors import get_connector
from pricing.lider_candidates import resolve_lider_weighted_candidates
from pricing.models import (
    CollectionJob,
    CollectionRun,
    CurrentPrice,
    ListItem,
    Mapping,
    MappingCandidate,
    ProductList,
    Retailer,
)
from pricing.worker import (
    _has_fresh_current_price,
)


class Command(BaseCommand):
    help = "Reaplica preços recentes e confirma correspondências seguras sem aprovação manual."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, required=True)
        parser.add_argument("--connector-key", default="lider")
        parser.add_argument(
            "--use-llm",
            action="store_true",
            help="Usa IA com medida compatível e âncora de nome distintiva.",
        )
        parser.add_argument(
            "--resolve-lider-weighted",
            action="store_true",
            help="Consulta o detalhe de itens vendidos por peso para confirmar a unidade.",
        )

    def handle(self, *args, **options):
        try:
            product_list = ProductList.objects.get(pk=options["list_id"], archived=False)
        except ProductList.DoesNotExist as error:
            raise CommandError("Lista ativa não encontrada.") from error

        retailers = list(
            Retailer.objects.filter(connector_key=options["connector_key"], active=True).order_by(
                "order", "name"
            )
        )
        if not retailers:
            raise CommandError("Nenhuma unidade ativa encontrada para esse conector.")

        items = list(
            ListItem.objects.filter(
                product_list=product_list,
                active=True,
                product__active=True,
            )
            .select_related("product")
            .order_by("position", "id")
        )
        if not items:
            raise CommandError("A lista não contém produtos ativos.")

        product_ids = {item.product_id for item in items}
        counts = defaultdict(int)
        counts["unsafe_automatic_links_reverted"] = self._revert_unsafe_automatic_links(
            product_ids, retailers
        )
        candidates_by_pair = defaultdict(list)
        cutoff = timezone.now() - AUTO_MATCH_CANDIDATE_MAX_AGE
        recent_candidates = list(
            MappingCandidate.objects.filter(
                product_id__in=product_ids,
                retailer__in=retailers,
                dismissed=False,
                generated_at__gte=cutoff,
            ).select_related("product", "retailer")
        )
        for candidate in recent_candidates:
            candidates_by_pair[(candidate.product_id, candidate.retailer_id)].append(candidate)

        # A search for one list item can return another item from the same store.
        # Keep those captured listings reusable after validating them against the
        # target item's name, protected variants, and exact measure.
        global_candidates_by_key = {}
        for candidate in (
            MappingCandidate.objects.filter(
                retailer__in=retailers,
                dismissed=False,
                generated_at__gte=cutoff,
            )
            .exclude(external_id="")
            .select_related("product", "retailer")
        ):
            key = (candidate.retailer_id, candidate.external_id, candidate.product_url)
            current = global_candidates_by_key.get(key)
            if current is None or (
                bool(candidate.observed_price),
                candidate.generated_at,
                candidate.score,
            ) > (
                bool(current.observed_price),
                current.generated_at,
                current.score,
            ):
                global_candidates_by_key[key] = candidate
        global_candidates_by_retailer_token = defaultdict(list)
        for candidate in global_candidates_by_key.values():
            tokens = set(_name_match_text(f"{candidate.brand} {candidate.name}".strip()).split())
            for token in tokens:
                global_candidates_by_retailer_token[(candidate.retailer_id, token)].append(
                    candidate
                )

        run = CollectionRun.objects.create(
            kind=CollectionRun.Kind.DISCOVERY,
            product_list=product_list,
            started_at=timezone.now(),
            status=CollectionRun.Status.QUEUED,
            idempotency_key=f"reconcile-captured:{product_list.pk}:{uuid.uuid4()}",
            totals={"purpose": "reaplicar_precos_capturados"},
        )
        offline_jobs = 0
        pending_collection_mappings = []
        now = timezone.now()
        lider_connector = get_connector("lider") if options["resolve_lider_weighted"] else None

        for item in items:
            for retailer in retailers:
                with transaction.atomic():
                    mapping, _ = Mapping.objects.get_or_create(
                        product=item.product,
                        retailer=retailer,
                        defaults={"status": Mapping.Status.UNRESOLVED},
                    )
                    CollectionJob.objects.create(
                        run=run,
                        kind=CollectionJob.Kind.DISCOVERY,
                        product=item.product,
                        retailer=retailer,
                        mapping=mapping,
                        status=CollectionJob.Status.COMPLETE,
                        idempotency_key=f"{run.pk}:{mapping.pk}:reconcile",
                    )
                    offline_jobs += 1
                    pair_candidates = candidates_by_pair[(item.product_id, retailer.pk)]
                    if (
                        lider_connector
                        and retailer.connector_key == "lider"
                        and not _has_fresh_current_price(mapping)
                    ):
                        resolve_lider_weighted_candidates(mapping, pair_candidates, lider_connector)
                    match, match_count = find_unique_candidate(mapping, pair_candidates)
                    global_match_count = 0
                    global_pool = {}
                    if not match and mapping.status not in {
                        Mapping.Status.NOT_SOLD,
                        Mapping.Status.REJECTED,
                    }:
                        product_tokens = set(_name_match_text(item.product.description).split())
                        global_pool = {}
                        for token in product_tokens:
                            for source_candidate in global_candidates_by_retailer_token.get(
                                (retailer.pk, token), ()
                            ):
                                if source_candidate.product_id != item.product_id:
                                    global_pool[source_candidate.pk] = source_candidate
                        revalidated_candidates = []
                        for source_candidate in global_pool.values():
                            candidate_copy = copy(source_candidate)
                            candidate_copy.product_id = item.product_id
                            revalidated_candidates.append(candidate_copy)
                        global_match, global_match_count = find_unique_candidate(
                            mapping, revalidated_candidates
                        )
                        if global_match:
                            candidate_copy, _ = global_match
                            source_candidate = global_pool[candidate_copy.pk]
                            candidate = self._persist_reused_candidate(mapping, source_candidate)
                            assessment = assess_candidate(mapping, candidate) if candidate else None
                            if candidate and assessment:
                                match = (candidate, assessment)
                                counts["global_candidates_reused"] += 1
                    llm_suggestion = None
                    assessment = None
                    if not match and options["use_llm"] and pair_candidates:
                        cached = mapping.evidence.get("llm_candidate_suggestion", {})
                        cached_candidate = next(
                            (c for c in pair_candidates if c.pk == cached.get("candidate_id")),
                            None,
                        )
                        if cached_candidate:
                            cached_assessment = assess_candidate(
                                mapping, cached_candidate, allow_llm_semantic=True
                            )
                            if (
                                cached_assessment
                                and cached_assessment.get("rule") == "llama_semantic_match"
                            ):
                                cached_details = {
                                    "model": cached.get("model", "cached-selection"),
                                    "reason": cached.get(
                                        "reason", "Revalidado após checagem de nome e medida."
                                    ),
                                }
                                if cached.get("confidence") is not None:
                                    cached_details["confidence"] = cached.get("confidence")
                                cached_assessment["llm_suggestion"] = cached_details
                                if _safe_llm_semantic_match(
                                    mapping, cached_candidate, cached_assessment
                                ):
                                    llm_suggestion = (cached_candidate, cached_assessment)
                        if not llm_suggestion:
                            llm_suggestion = suggest_llm_candidate(mapping, pair_candidates)
                        if llm_suggestion:
                            persist_llm_suggestion(mapping, llm_suggestion)
                            match = llm_suggestion
                            counts["llm_matches_selected"] += 1

                    candidate = None
                    search_price_saved = False
                    repaired = False
                    if match and mapping.status not in {
                        Mapping.Status.NOT_SOLD,
                        Mapping.Status.REJECTED,
                    }:
                        candidate, assessment = match
                        if mapping.status == Mapping.Status.CONFIRMED:
                            repaired = refresh_confirmed_automatically(
                                mapping, candidate, assessment=assessment
                            )
                            if repaired:
                                mapping.refresh_from_db()
                        else:
                            confirm_automatically(mapping, candidate, assessment=assessment)
                            mapping.refresh_from_db()

                        if repaired:
                            counts["links_corrected"] += 1
                        if mapping.status == Mapping.Status.CONFIRMED:
                            counts["links_confirmed"] += 1
                    elif mapping.status not in {
                        Mapping.Status.CONFIRMED,
                        Mapping.Status.NOT_SOLD,
                        Mapping.Status.REJECTED,
                    }:
                        if pair_candidates:
                            mapping.status = Mapping.Status.CANDIDATE
                            counts["with_candidates_unmatched"] += 1
                        else:
                            counts["without_candidates"] += 1

                    mapping.evidence = {
                        **mapping.evidence,
                        "captured_price_reconciliation": {
                            "run_id": run.pk,
                            "processed_at": now.isoformat(),
                            "candidates_considered": len(pair_candidates),
                            "matching_candidates": match_count,
                            "global_candidates_considered": len(global_pool)
                            if not match_count
                            else 0,
                            "global_matching_candidates": global_match_count,
                            "selected_candidate_id": candidate.pk if candidate else None,
                            "llm_match": bool(
                                candidate
                                and assessment
                                and assessment.get("rule") == "llama_semantic_match"
                            ),
                            "llm_suggestion_candidate_id": (
                                llm_suggestion[0].pk if llm_suggestion else None
                            ),
                            "search_price_saved": search_price_saved,
                            "link_corrected": repaired,
                        },
                    }
                    mapping.save(update_fields=["status", "evidence", "updated_at"])

                    if (
                        mapping.status == Mapping.Status.CONFIRMED
                        and not search_price_saved
                        and (match or not _has_fresh_current_price(mapping))
                    ):
                        pending_collection_mappings.append(mapping.pk)

        pending_collection_jobs = 0
        with transaction.atomic():
            mappings_to_collect = Mapping.objects.filter(
                pk__in=pending_collection_mappings
            ).select_related("product", "retailer")
            for mapping in mappings_to_collect:
                _, created = CollectionJob.objects.get_or_create(
                    idempotency_key=f"{run.pk}:{mapping.pk}:collect",
                    defaults={
                        "run": run,
                        "kind": CollectionJob.Kind.COLLECT,
                        "product": mapping.product,
                        "retailer": mapping.retailer,
                        "mapping": mapping,
                        "priority": 20,
                    },
                )
                pending_collection_jobs += int(created)
            counts["direct_collection_queued"] = pending_collection_jobs
            run.totals = {
                "jobs": offline_jobs + pending_collection_jobs,
                "concluidos": offline_jobs,
                "fila_coleta_direta": pending_collection_jobs,
                **dict(counts),
            }
            if pending_collection_jobs:
                run.status = CollectionRun.Status.RUNNING
                run.finished_at = None
            else:
                run.status = CollectionRun.Status.COMPLETE
                run.finished_at = timezone.now()
            run.save(update_fields=["totals", "status", "finished_at"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Lista: {product_list.name} ({len(items)} produtos)\n"
                f"Unidades: {len(retailers)} | vínculos processados: {offline_jobs}\n"
                f"Preços recentes lançados: {counts['prices_reapplied']}\n"
                f"Vínculos corrigidos: {counts['links_corrected']}\n"
                f"Vínculos confirmados: {counts['links_confirmed']}\n"
                f"Candidatos globais reutilizados: {counts['global_candidates_reused']}\n"
                f"Correspondências semânticas selecionadas: {counts['llm_matches_selected']}\n"
                f"Vínculos inseguros desfeitos: {counts['unsafe_automatic_links_reverted']}\n"
                f"Coletas diretas na fila: {pending_collection_jobs}\n"
                f"Candidatos sem correspondência: {counts['with_candidates_unmatched']}\n"
                f"Sem candidatos capturados: {counts['without_candidates']}\n"
                f"Execução: {run.pk}"
            )
        )

    def _persist_reused_candidate(self, mapping, source):
        lookup = {
            "product_id": mapping.product_id,
            "retailer_id": mapping.retailer_id,
            "external_id": source.external_id,
            "product_url": source.product_url,
        }
        candidate = MappingCandidate.objects.filter(**lookup).first()
        if candidate and candidate.dismissed:
            return None
        provenance = {
            "reused_from_product_id": source.product_id,
            "reused_from_product": source.product.description,
            "reuse_reason": (
                "Candidato de outro item do mesmo catálogo, revalidado por nome e medida."
            ),
            "reused_at": timezone.now().isoformat(),
        }
        defaults = {
            "external_sku": source.external_sku,
            "external_gtin": source.external_gtin,
            "name": source.name,
            "brand": source.brand,
            "measure": source.measure,
            "score": source.score,
            "reasons": source.reasons,
            "vetoes": source.vetoes,
            "evidence": {**source.evidence, "global_candidate_reuse": provenance},
            "observed_price": source.observed_price,
            "generated_at": source.generated_at,
            "dismissed": False,
        }
        if candidate:
            for field, value in defaults.items():
                setattr(candidate, field, value)
            candidate.save(update_fields=[*defaults.keys()])
            return candidate
        return MappingCandidate.objects.create(**lookup, **defaults)

    def _revert_unsafe_automatic_links(self, product_ids, retailers):
        mappings = Mapping.objects.filter(
            product_id__in=product_ids,
            retailer__in=retailers,
            status=Mapping.Status.CONFIRMED,
            method=Mapping.Method.AUTOMATIC,
            evidence__auto_match__candidate_id__isnull=False,
        ).select_related("product", "retailer")
        reverted = 0
        for mapping in mappings:
            auto_match = mapping.evidence.get("auto_match", {})
            candidate = MappingCandidate.objects.filter(
                pk=auto_match.get("candidate_id"),
                product_id=mapping.product_id,
                retailer_id=mapping.retailer_id,
            ).first()
            was_semantic = auto_match.get("rule") == "llama_semantic_match"
            assessment = (
                assess_candidate(mapping, candidate, allow_llm_semantic=was_semantic)
                if candidate
                else None
            )
            safe = bool(assessment and not was_semantic)
            if assessment and was_semantic:
                # Recheck prior AI links through semantic safeguards even if
                # today's scorer labels the same candidate as deterministic.
                assessment["rule"] = "llama_semantic_match"
                assessment["llm_match"] = (
                    auto_match.get("llm_suggestion") or auto_match.get("llm_match") or {}
                )
                safe = _safe_llm_semantic_match(mapping, candidate, assessment)
            if safe:
                continue
            before = {
                "status": mapping.status,
                "external_id": mapping.external_id,
                "catalog_name": mapping.catalog_name,
                "catalog_measure": mapping.catalog_measure,
                "method": mapping.method,
            }
            CurrentPrice.objects.filter(mapping=mapping).delete()
            mapping.status = Mapping.Status.CANDIDATE
            mapping.external_id = ""
            mapping.external_sku = ""
            mapping.external_gtin = ""
            mapping.product_url = ""
            mapping.catalog_name = ""
            mapping.catalog_brand = ""
            mapping.catalog_measure = ""
            mapping.method = ""
            mapping.score = None
            mapping.confirmed_by = None
            mapping.confirmed_at = None
            mapping.last_validated_at = None
            audit_evidence = {
                "candidate_id": auto_match.get("candidate_id"),
                "catalog_name": auto_match.get("catalog_name", ""),
                "reason": "Identidade, categoria, variante, embalagem ou medida incompatível.",
                "reverted_at": timezone.now().isoformat(),
            }
            mapping.evidence = {
                **mapping.evidence,
                "reverted_unsafe_automatic_match": audit_evidence,
            }
            mapping.evidence.pop("auto_match", None)
            mapping.evidence.pop("candidate_evidence", None)
            mapping.save()
            record_audit(
                None,
                "mapeamento_automatico_revertido_por_regra_de_identidade",
                mapping,
                before=before,
                after={
                    "status": mapping.status,
                    "candidate_id": audit_evidence["candidate_id"],
                    "catalog_name": audit_evidence["catalog_name"],
                    "reason": audit_evidence["reason"],
                },
            )
            reverted += 1
        return reverted
