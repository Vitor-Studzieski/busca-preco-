import uuid
from collections import defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pricing.auto_mapping import (
    AUTO_MATCH_CANDIDATE_MAX_AGE,
    confirm_automatically,
    find_unique_candidate,
)
from pricing.models import (
    CollectionJob,
    CollectionRun,
    ListItem,
    Mapping,
    MappingCandidate,
    ProductList,
    Retailer,
)

FINAL_MAPPING_STATUSES = {
    Mapping.Status.CONFIRMED,
    Mapping.Status.NOT_SOLD,
    Mapping.Status.REJECTED,
}


class Command(BaseCommand):
    help = "Revisa em lote os candidatos e confirma somente nomes e medidas equivalentes."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, required=True)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--max-age-days", type=int, default=30)

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            product_list = ProductList.objects.get(pk=options["list_id"], archived=False)
        except ProductList.DoesNotExist as error:
            raise CommandError("Lista ativa não encontrada.") from error

        max_age_days = options["max_age_days"]
        if max_age_days < 1:
            raise CommandError("--max-age-days precisa ser pelo menos 1.")

        items = list(
            ListItem.objects.filter(
                product_list=product_list,
                active=True,
                product__active=True,
            )
            .select_related("product")
            .order_by("position", "id")
        )
        product_ids = {item.product_id for item in items}
        retailers = list(Retailer.objects.filter(active=True).order_by("order", "name"))
        mappings = list(
            Mapping.objects.filter(product_id__in=product_ids, retailer__in=retailers)
            .select_related("product", "retailer")
            .order_by("product_id", "retailer__order", "id")
        )
        pending = [mapping for mapping in mappings if mapping.status not in FINAL_MAPPING_STATUSES]

        cutoff = timezone.now() - min(AUTO_MATCH_CANDIDATE_MAX_AGE, timedelta(days=max_age_days))
        candidates_by_pair = defaultdict(list)
        candidates = MappingCandidate.objects.filter(
            product_id__in=product_ids,
            retailer__in=retailers,
            dismissed=False,
            generated_at__gte=cutoff,
        ).select_related("product", "retailer")
        for candidate in candidates:
            candidates_by_pair[(candidate.product_id, candidate.retailer_id)].append(candidate)

        reviewed_at = timezone.now()
        counts = defaultdict(int)
        candidate_rows_considered = 0
        newly_confirmed = {}
        dry_run = options["dry_run"]
        for mapping in pending:
            pair_candidates = candidates_by_pair[(mapping.product_id, mapping.retailer_id)]
            candidate_rows_considered += len(pair_candidates)
            match, match_count = find_unique_candidate(mapping, pair_candidates)
            if not pair_candidates:
                decision = "sem_candidato"
            elif match_count > 1:
                decision = "ambiguo"
            elif match:
                decision = "confirmar_automaticamente"
            else:
                decision = "sem_correspondencia_exata"
            counts[decision] += 1

            if dry_run:
                continue

            evidence = {
                "reviewed_at": reviewed_at.isoformat(),
                "decision": decision,
                "candidates_considered": len(pair_candidates),
                "exact_name_and_measure_matches": match_count,
                "rule": "nome_igual_ignorando_ordem_e_abreviacoes_conhecidas_medida_igual",
            }
            if match:
                candidate, match_evidence = match
                if confirm_automatically(mapping, candidate):
                    evidence["candidate_id"] = candidate.pk
                    evidence["match_evidence"] = match_evidence
                    newly_confirmed[mapping.pk] = mapping
                else:
                    evidence["decision"] = "nao_confirmado_estado_alterado"
            mapping.evidence = {**mapping.evidence, "batch_review": evidence}
            mapping.save(update_fields=["evidence", "updated_at"])

        collection_run = None
        if newly_confirmed and not dry_run:
            collection_run = CollectionRun.objects.create(
                kind=CollectionRun.Kind.LIST,
                product_list=product_list,
                status=CollectionRun.Status.QUEUED,
                idempotency_key=f"batch-review:{product_list.pk}:{uuid.uuid4()}",
                totals={"purpose": "revisao_automatica"},
            )
            for mapping in newly_confirmed.values():
                CollectionJob.objects.create(
                    run=collection_run,
                    kind=CollectionJob.Kind.COLLECT,
                    product=mapping.product,
                    retailer=mapping.retailer,
                    mapping=mapping,
                    priority=20,
                    idempotency_key=f"{collection_run.pk}:{mapping.pk}:review-collect",
                )

        self.stdout.write(
            "\n".join(
                [
                    f"Lista: {product_list.name} ({product_list.pk})",
                    f"Produtos: {len(items)} | mercados ativos: {len(retailers)}",
                    f"Combinações pendentes revisadas: {len(pending)}",
                    f"Combinações com candidatos: {len(pending) - counts['sem_candidato']}",
                    f"Registros de candidatos considerados: {candidate_rows_considered}",
                    f"Aprovados por nome e medida exatos: {counts['confirmar_automaticamente']}",
                    f"Ambíguos mantidos pendentes: {counts['ambiguo']}",
                    f"Sem correspondência exata: {counts['sem_correspondencia_exata']}",
                    f"Sem candidato disponível: {counts['sem_candidato']}",
                    f"Coletas na fila: {collection_run.jobs.count() if collection_run else 0}",
                    "Modo: prévia sem alterações" if dry_run else "Modo: aplicado",
                ]
            )
        )
