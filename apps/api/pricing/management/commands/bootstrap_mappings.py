import uuid
from collections import defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from pricing.auto_mapping import (
    AUTO_MATCH_CANDIDATE_MAX_AGE,
    confirm_automatically,
    find_unique_candidate,
)
from pricing.comparison import create_collection_run
from pricing.models import (
    CollectionJob,
    CollectionRun,
    ListItem,
    Mapping,
    MappingCandidate,
    Retailer,
)


class Command(BaseCommand):
    help = "Confirma nomes e medidas idênticos, busca lacunas recentes e coleta preços diretos."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        product_ids = list(
            ListItem.objects.filter(
                active=True,
                product__active=True,
                product_list__archived=False,
            )
            .values_list("product_id", flat=True)
            .distinct()
        )
        retailers = list(Retailer.objects.filter(active=True))
        if not product_ids or not retailers:
            self.stdout.write("Não há produtos ativos ou mercados ativos para mapear.")
            return

        if options["dry_run"]:
            mappings = list(
                Mapping.objects.filter(product_id__in=product_ids, retailer__active=True)
                .select_related("product", "retailer")
                .order_by("product_id", "retailer__order")
            )
        else:
            mappings = []
            for product_id in product_ids:
                for retailer in retailers:
                    mapping, _ = Mapping.objects.get_or_create(
                        product_id=product_id,
                        retailer=retailer,
                        defaults={"status": Mapping.Status.UNRESOLVED},
                    )
                    mappings.append(mapping)

        candidates_by_pair = defaultdict(list)
        for candidate in MappingCandidate.objects.filter(
            product_id__in=product_ids,
            retailer__active=True,
            dismissed=False,
            generated_at__gte=timezone.now() - AUTO_MATCH_CANDIDATE_MAX_AGE,
        ).select_related("product", "retailer"):
            candidates_by_pair[(candidate.product_id, candidate.retailer_id)].append(candidate)

        newly_confirmed = 0
        ambiguous = set()
        for mapping in sorted(mappings, key=lambda row: (row.product_id, row.retailer.order)):
            if mapping.status in {
                Mapping.Status.CONFIRMED,
                Mapping.Status.NOT_SOLD,
                Mapping.Status.REJECTED,
            }:
                continue
            group = candidates_by_pair[(mapping.product_id, mapping.retailer_id)]
            match, match_count = find_unique_candidate(mapping, group)
            if match_count > 1:
                ambiguous.add(mapping.pk)
            if not match:
                continue
            if options["dry_run"]:
                newly_confirmed += 1
                continue
            candidate, _ = match
            if confirm_automatically(mapping, candidate):
                newly_confirmed += 1

        pending_without_candidates = [
            mapping
            for mapping in mappings
            if mapping.status
            not in {
                Mapping.Status.CONFIRMED,
                Mapping.Status.NOT_SOLD,
                Mapping.Status.REJECTED,
            }
            and not candidates_by_pair[(mapping.product_id, mapping.retailer_id)]
        ]
        active_discovery_ids = set(
            CollectionJob.objects.filter(
                mapping__in=pending_without_candidates,
                kind=CollectionJob.Kind.DISCOVERY,
                status__in=[
                    CollectionJob.Status.QUEUED,
                    CollectionJob.Status.LEASED,
                    CollectionJob.Status.RETRY,
                ],
            ).values_list("mapping_id", flat=True)
        )
        recent_discovery_cutoff = timezone.now() - timedelta(days=1)
        recent_discovery_ids = set(
            CollectionJob.objects.filter(
                mapping__in=pending_without_candidates,
                kind=CollectionJob.Kind.DISCOVERY,
                status=CollectionJob.Status.COMPLETE,
                updated_at__gte=recent_discovery_cutoff,
            ).values_list("mapping_id", flat=True)
        )
        mappings_to_search = [
            mapping
            for mapping in pending_without_candidates
            if mapping.pk not in active_discovery_ids and mapping.pk not in recent_discovery_ids
        ]
        if options["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    f"Prévia: {newly_confirmed} vínculo(s) único(s) de alta confiança, "
                    f"{len(ambiguous)} célula(s) ambígua(s), "
                    f"{len(pending_without_candidates)} célula(s) sem candidato, "
                    f"{len(mappings_to_search)} nova(s) busca(s) necessária(s). "
                    "Execute sem --dry-run para aplicar."
                )
            )
            return

        discovery_jobs = 0
        if mappings_to_search:
            discovery_run = CollectionRun.objects.create(
                kind=CollectionRun.Kind.DISCOVERY,
                status=CollectionRun.Status.QUEUED,
                idempotency_key=f"bootstrap-discovery:{uuid.uuid4()}",
                totals={"purpose": "primeiro_mapeamento"},
            )
            for mapping in mappings_to_search:
                _, created = CollectionJob.objects.get_or_create(
                    idempotency_key=f"{discovery_run.pk}:{mapping.pk}:discover",
                    defaults={
                        "run": discovery_run,
                        "kind": CollectionJob.Kind.DISCOVERY,
                        "product": mapping.product,
                        "retailer": mapping.retailer,
                        "mapping": mapping,
                        "priority": 8,
                    },
                )
                discovery_jobs += int(created)

        collection_run = None
        if newly_confirmed:
            collection_run = create_collection_run(
                product_list=None,
                kind=CollectionRun.Kind.LIST,
                idempotency_key=f"bootstrap-collect:{uuid.uuid4()}",
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Vínculos confirmados automaticamente: {newly_confirmed}. "
                f"Células ambíguas mantidas para revisão: {len(ambiguous)}. "
                f"Novas buscas enfileiradas: {discovery_jobs}. "
                "Coletas diretas enfileiradas: "
                f"{collection_run.jobs.count() if collection_run else 0}."
            )
        )
