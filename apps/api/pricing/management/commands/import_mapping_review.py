import uuid
from collections import defaultdict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook

from pricing.audit import record_audit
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
from pricing.normalization import normalize_gtin

FINAL_MAPPING_STATUSES = {
    Mapping.Status.CONFIRMED,
    Mapping.Status.NOT_SOLD,
    Mapping.Status.REJECTED,
}
VALID_ACTIONS = {"Confirmar", "Produto diferente", "Não vende", "Pesquisar novamente"}


class Command(BaseCommand):
    help = "Aplica no sistema as decisões marcadas na planilha de revisão manual."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, required=True)
        parser.add_argument("--input", type=Path, required=True)
        parser.add_argument("--dry-run", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            product_list = ProductList.objects.get(pk=options["list_id"], archived=False)
        except ProductList.DoesNotExist as error:
            raise CommandError("Lista ativa não encontrada.") from error

        input_path = options["input"]
        if not input_path.is_file():
            raise CommandError(f"Arquivo não encontrado: {input_path}")
        try:
            workbook = load_workbook(input_path, read_only=True, data_only=True)
            sheet = workbook["Revisão manual"]
        except Exception as error:
            raise CommandError("O arquivo não contém a aba 'Revisão manual'.") from error

        decisions = defaultdict(list)
        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            action = str(row[0] or "").strip()
            if not action:
                continue
            if action not in VALID_ACTIONS:
                raise CommandError(f"Ação inválida na linha {row_number}: {action}")
            try:
                mapping_id = int(row[1])
                candidate_id = int(row[2]) if row[2] not in (None, "") else None
            except (TypeError, ValueError) as error:
                raise CommandError(
                    f"ID de vínculo/candidato inválido na linha {row_number}."
                ) from error
            decisions[mapping_id].append((row_number, action, candidate_id))

        if not decisions:
            self.stdout.write("Nenhuma decisão marcada; nada foi alterado.")
            return

        product_ids = set(
            ListItem.objects.filter(
                product_list=product_list,
                active=True,
                product__active=True,
            ).values_list("product_id", flat=True)
        )
        retailers = {retailer.pk: retailer for retailer in Retailer.objects.filter(active=True)}
        mappings = {
            mapping.pk: mapping
            for mapping in Mapping.objects.filter(pk__in=decisions).select_related(
                "product", "retailer"
            )
        }
        candidates = {}
        candidate_ids = {
            candidate_id
            for entries in decisions.values()
            for _, _, candidate_id in entries
            if candidate_id is not None
        }
        if candidate_ids:
            candidates = {
                candidate.pk: candidate
                for candidate in MappingCandidate.objects.filter(pk__in=candidate_ids)
            }

        normalized_decisions = []
        for mapping_id, entries in decisions.items():
            mapping = mappings.get(mapping_id)
            if (
                mapping is None
                or mapping.product_id not in product_ids
                or mapping.retailer_id not in retailers
            ):
                raise CommandError(f"O vínculo {mapping_id} não pertence à lista informada.")
            if mapping.status in FINAL_MAPPING_STATUSES:
                raise CommandError(
                    f"O vínculo {mapping_id} já foi finalizado; gere uma planilha atualizada."
                )
            actions = [action for _, action, _ in entries]
            if "Não vende" in actions and len(set(actions)) > 1:
                raise CommandError(f"Decisões conflitantes para o vínculo {mapping_id}.")
            if actions.count("Não vende") > 1:
                raise CommandError(f"Marque 'Não vende' uma vez para o vínculo {mapping_id}.")
            if "Pesquisar novamente" in actions and "Confirmar" in actions:
                raise CommandError(f"Decisões conflitantes para o vínculo {mapping_id}.")
            if actions.count("Confirmar") > 1:
                raise CommandError(
                    f"Há mais de um candidato marcado para confirmação no vínculo {mapping_id}."
                )
            for row_number, action, candidate_id in entries:
                candidate = candidates.get(candidate_id) if candidate_id else None
                if action in {"Confirmar", "Produto diferente"} and candidate is None:
                    raise CommandError(f"A linha {row_number} exige um candidato válido.")
                if candidate and candidate.dismissed:
                    raise CommandError(f"O candidato da linha {row_number} já foi descartado.")
                if candidate and (
                    candidate.product_id != mapping.product_id
                    or candidate.retailer_id != mapping.retailer_id
                ):
                    raise CommandError(
                        f"O candidato da linha {row_number} pertence a outro produto/mercado."
                    )
                if action == "Confirmar" and not (
                    candidate.external_id or candidate.external_sku or candidate.product_url
                ):
                    raise CommandError(
                        f"O candidato da linha {row_number} não possui chave direta."
                    )
                normalized_decisions.append((mapping, row_number, action, candidate))

        if options["dry_run"]:
            counts = defaultdict(int)
            for _, _, action, _ in normalized_decisions:
                counts[action] += 1
            self.stdout.write(
                f"Prévia: {len(decisions)} vínculo(s), "
                + ", ".join(f"{action}: {counts[action]}" for action in sorted(counts))
                + ". Nenhuma alteração feita."
            )
            return

        now = timezone.now()
        to_collect = {}
        to_search = {}
        for mapping, _row_number, action, candidate in normalized_decisions:
            before_status = mapping.status
            if action == "Confirmar":
                mapping.external_id = candidate.external_id
                mapping.external_sku = candidate.external_sku
                mapping.external_gtin = normalize_gtin(candidate.external_gtin) or ""
                mapping.product_url = candidate.product_url
                mapping.catalog_name = candidate.name
                mapping.catalog_brand = candidate.brand
                mapping.catalog_measure = candidate.measure
                mapping.method = Mapping.Method.MANUAL
                mapping.status = Mapping.Status.CONFIRMED
                mapping.confirmed_by = None
                mapping.confirmed_at = now
                mapping.last_validated_at = now
                mapping.evidence = {
                    "reviewed_by_user": True,
                    "review_source": str(input_path.name),
                    "candidate_id": candidate.pk,
                    "candidate_evidence": candidate.evidence,
                }
                mapping.full_clean()
                mapping.save()
                CurrentPrice.objects.filter(mapping=mapping).delete()
                to_collect[mapping.pk] = mapping
                record_audit(
                    None,
                    "mapeamento.confirmado_planilha",
                    mapping,
                    before={"status": before_status},
                    after={"status": mapping.status, "candidate_id": candidate.pk},
                )
            elif action in {"Produto diferente", "Pesquisar novamente"}:
                if candidate:
                    candidate.dismissed = True
                    candidate.save(update_fields=["dismissed"])
                if action == "Pesquisar novamente":
                    mapping.status = Mapping.Status.UNRESOLVED
                    mapping.external_id = ""
                    mapping.external_sku = ""
                    mapping.external_gtin = ""
                    mapping.product_url = ""
                    mapping.catalog_name = ""
                    mapping.catalog_brand = ""
                    mapping.catalog_measure = ""
                    mapping.method = ""
                    mapping.confirmed_by = None
                    mapping.confirmed_at = None
                    mapping.last_validated_at = None
                    mapping.evidence = {
                        **mapping.evidence,
                        "manual_search_requested_at": now.isoformat(),
                    }
                    CurrentPrice.objects.filter(mapping=mapping).delete()
                    to_search[mapping.pk] = mapping
                    mapping.save()
                elif not mapping.product.candidates.filter(
                    retailer=mapping.retailer, dismissed=False
                ).exists():
                    mapping.status = Mapping.Status.UNRESOLVED
                    mapping.save(update_fields=["status", "evidence", "updated_at"])
                record_audit(
                    None,
                    "mapeamento.candidato_rejeitado_planilha",
                    mapping,
                    before={"status": before_status},
                    after={
                        "status": mapping.status,
                        "candidate_id": candidate.pk if candidate else None,
                        "action": action,
                    },
                )
            elif action == "Não vende":
                mapping.status = Mapping.Status.NOT_SOLD
                mapping.external_id = ""
                mapping.external_sku = ""
                mapping.external_gtin = ""
                mapping.product_url = ""
                mapping.catalog_name = ""
                mapping.catalog_brand = ""
                mapping.catalog_measure = ""
                mapping.method = Mapping.Method.MANUAL
                mapping.confirmed_by = None
                mapping.confirmed_at = now
                mapping.evidence = {
                    "reviewed_by_user": True,
                    "review_source": str(input_path.name),
                    "not_sold": True,
                }
                mapping.save()
                CurrentPrice.objects.filter(mapping=mapping).delete()
                record_audit(
                    None,
                    "mapeamento.nao_vendido_planilha",
                    mapping,
                    before={"status": before_status},
                    after={"status": mapping.status},
                )

        collection_run = None
        if to_collect or to_search:
            run_kind = CollectionRun.Kind.LIST if to_collect else CollectionRun.Kind.DISCOVERY
            collection_run = CollectionRun.objects.create(
                kind=run_kind,
                product_list=product_list,
                status=CollectionRun.Status.QUEUED,
                idempotency_key=f"import-review:{product_list.pk}:{uuid.uuid4()}",
                totals={"purpose": "decisoes_planilha"},
            )
            for mapping in to_collect.values():
                CollectionJob.objects.create(
                    run=collection_run,
                    kind=CollectionJob.Kind.COLLECT,
                    product=mapping.product,
                    retailer=mapping.retailer,
                    mapping=mapping,
                    priority=20,
                    idempotency_key=f"{collection_run.pk}:{mapping.pk}:review-collect",
                )
            for mapping in to_search.values():
                CollectionJob.objects.create(
                    run=collection_run,
                    kind=CollectionJob.Kind.DISCOVERY,
                    product=mapping.product,
                    retailer=mapping.retailer,
                    mapping=mapping,
                    priority=10,
                    idempotency_key=f"{collection_run.pk}:{mapping.pk}:review-discover",
                )

        self.stdout.write(
            f"Decisões aplicadas: {len(normalized_decisions)}. "
            f"Vínculos confirmados: {len(to_collect)}. "
            f"Novas buscas: {len(to_search)}. "
            f"Jobs na fila: {collection_run.jobs.count() if collection_run else 0}."
        )
