from django.db import transaction
from pricing.models import CollectionJob, CollectionRun

with transaction.atomic():
    run = CollectionRun.objects.select_for_update().get(pk=218)
    if run.finished_at or run.status != CollectionRun.Status.RUNNING:
        raise RuntimeError("A rodada não está em execução; crie uma continuação antes de retentar.")
    failed = CollectionJob.objects.filter(run=run, status=CollectionJob.Status.FAILED, error_code="format_changed")
    created = 0
    for job in failed:
        _, added = CollectionJob.objects.get_or_create(
            idempotency_key=f"218:retentativa-formato:{job.pk}",
            defaults={"run": run, "kind": job.kind, "product_id": job.product_id,
                      "retailer_id": job.retailer_id, "mapping_id": job.mapping_id, "priority": 20},
        )
        created += int(added)
    print("Novas tentativas:", created)
