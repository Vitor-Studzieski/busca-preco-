import os

from django.db import transaction

from pricing.audit import record_audit
from pricing.auto_mapping import structured_assessment
from pricing.catalog_engine import match_product
from pricing.models import CollectionJob, CollectionRun, CurrentPrice, Mapping, MappingCandidate
from pricing.queue_policy import stamp_run

apply = os.environ.get("APPLY") == "1"
targets = Mapping.objects.filter(
    jobs__run_id__in=[218, 219],
    jobs__kind=CollectionJob.Kind.COLLECT,
    jobs__error_code="revalidacao_pendente",
    status=Mapping.Status.CONFIRMED,
    method__in=[Mapping.Method.AUTOMATIC, Mapping.Method.GTIN],
).distinct().select_related("product", "retailer")
approved = []
for mapping in targets:
    if CurrentPrice.objects.filter(mapping=mapping).exists():
        continue
    layer, item, ranked = match_product(mapping.product, mapping.retailer)
    if not item or item.external_id != mapping.external_id:
        print("Revisão necessária", mapping.product.erp_code, mapping.retailer.slug)
        continue
    result = next(evaluation for entry, evaluation in ranked if entry.pk == item.pk)
    candidate = MappingCandidate.objects.filter(
        product=mapping.product, retailer=mapping.retailer, external_id=item.external_id,
        product_url=item.product_url, dismissed=False,
    ).first()
    assessment = structured_assessment(mapping, candidate, result, layer) if candidate else None
    if not assessment or candidate.name != mapping.catalog_name:
        print("Sem aprovação estruturada", mapping.product.erp_code, mapping.retailer.slug)
        continue
    approved.append((mapping, candidate, assessment, result))
    print("Aprovado", mapping.product.erp_code, mapping.retailer.slug, layer)

failed = CollectionJob.objects.filter(
    run_id=218, status=CollectionJob.Status.FAILED, error_code="format_changed"
).select_related("mapping")
failed_mappings = {job.mapping_id: job.mapping for job in failed if job.mapping_id}
print("Resumo", len(approved), "vínculos;", len(failed_mappings), "buscas; gravar", apply)
if apply:
    with transaction.atomic():
        run, created = CollectionRun.objects.get_or_create(
            idempotency_key="revalidacao-coletas-v2-final",
            defaults={"kind": CollectionRun.Kind.GLOBAL, "totals": {"purpose": "revalidacao_coletas_v2"}},
        )
        if created:
            stamp_run(run)
            for mapping, candidate, assessment, result in approved:
                locked = Mapping.objects.select_for_update().get(pk=mapping.pk)
                if locked.status != Mapping.Status.CONFIRMED or CurrentPrice.objects.filter(mapping=locked).exists():
                    continue
                snapshot = {
                    **assessment, "candidate_id": candidate.pk,
                    "catalog_name": candidate.name, "catalog_brand": candidate.brand,
                    "catalog_measure": candidate.measure,
                }
                locked.evidence = {**locked.evidence, "auto_match": snapshot,
                                   "revalidacao_estruturada": {"rodada": run.pk, "versao": run.totals["versions"]}}
                locked.rules_applied = result
                locked.save(update_fields=["evidence", "rules_applied", "updated_at"])
                record_audit(None, "mapeamento.revalidado_estruturado", locked, after={"run": run.pk})
                CollectionJob.objects.create(
                    run=run, kind=CollectionJob.Kind.COLLECT, product_id=locked.product_id,
                    retailer_id=locked.retailer_id, mapping=locked, priority=30,
                    idempotency_key=f"{run.pk}:coleta:{locked.pk}",
                )
            for mapping in failed_mappings.values():
                if mapping.status == Mapping.Status.CONFIRMED:
                    continue
                CollectionJob.objects.create(
                    run=run, kind=CollectionJob.Kind.DISCOVERY, product_id=mapping.product_id,
                    retailer_id=mapping.retailer_id, mapping=mapping, priority=15,
                    idempotency_key=f"{run.pk}:busca:{mapping.pk}",
                )
            print("Rodada criada", run.pk, "jobs", run.jobs.count())
        else:
            print("Rodada existente", run.pk)
