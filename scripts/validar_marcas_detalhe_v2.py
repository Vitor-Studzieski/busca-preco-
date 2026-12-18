import os

from django.db import transaction
from django.utils import timezone

from pricing.audit import record_audit
from pricing.auto_mapping import structured_snapshot_matches
from pricing.connectors import get_connector
from pricing.models import CollectionJob, CollectionRun, CurrentPrice, Mapping
from pricing.product_specs import identity_tokens
from pricing.queue_policy import stamp_run

apply = os.environ.get("APPLY") == "1"
targets = Mapping.objects.filter(
    jobs__run_id=220, jobs__kind=CollectionJob.Kind.COLLECT,
    jobs__error_code="revalidacao_pendente", status=Mapping.Status.CONFIRMED,
).distinct().select_related("product", "retailer")
approved = []
for mapping in targets:
    quote = get_connector(mapping.retailer.connector_key).collect_by_key(mapping.retailer, mapping)
    snapshot = mapping.evidence.get("auto_match", {})
    brand_tokens = identity_tokens(quote.brand) - {"original"}
    name_tokens = identity_tokens(quote.name)
    candidate_snapshot = dict(snapshot)
    candidate_snapshot["catalog_brand"] = quote.brand
    original = mapping.evidence
    mapping.evidence = {**original, "auto_match": candidate_snapshot}
    valid = (
        bool(brand_tokens) and brand_tokens <= name_tokens
        and (not mapping.external_id or quote.external_id == mapping.external_id)
        and (not mapping.external_sku or quote.external_sku == mapping.external_sku)
        and (not mapping.external_gtin or quote.external_gtin == mapping.external_gtin)
        and structured_snapshot_matches(mapping, quote.name, quote.brand, quote.measure)
    )
    mapping.evidence = original
    print("Detalhe", mapping.product.erp_code, mapping.retailer.slug, "válido", valid, flush=True)
    if valid:
        approved.append((mapping.pk, quote.brand, candidate_snapshot))

if apply:
    with transaction.atomic():
        run, created = CollectionRun.objects.get_or_create(
            idempotency_key="marcas-detalhe-v2-final",
            defaults={"kind": CollectionRun.Kind.GLOBAL, "totals": {"purpose": "marcas_detalhe_v2"}},
        )
        if created:
            stamp_run(run)
            for pk, brand, snapshot in approved:
                mapping = Mapping.objects.select_for_update().get(pk=pk)
                if mapping.status != Mapping.Status.CONFIRMED or CurrentPrice.objects.filter(mapping=mapping).exists():
                    continue
                before = mapping.catalog_brand
                mapping.catalog_brand = brand
                mapping.evidence = {
                    **mapping.evidence, "auto_match": snapshot,
                    "marca_validada_no_detalhe": {"rodada": run.pk, "data": timezone.now().isoformat()},
                }
                mapping.save(update_fields=["catalog_brand", "evidence", "updated_at"])
                record_audit(None, "mapeamento.marca_validada_no_detalhe", mapping,
                             before={"marca": before}, after={"marca": brand, "rodada": run.pk})
                CollectionJob.objects.create(
                    run=run, kind=CollectionJob.Kind.COLLECT, product_id=mapping.product_id,
                    retailer_id=mapping.retailer_id, mapping=mapping, priority=30,
                    idempotency_key=f"{run.pk}:coleta:{pk}",
                )
        print("Rodada", run.pk, "jobs", run.jobs.count())
