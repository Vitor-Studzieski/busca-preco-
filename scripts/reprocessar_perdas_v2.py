from django.db import transaction
from pricing.models import CollectionJob, CollectionRun, Mapping
from pricing.queue_policy import stamp_run

keys = [
    ("14884", "confianca-marilia"),
    ("193474", "lider-herculandia"),
    ("193474", "lider-pompeia"),
    ("200989", "lider-herculandia"),
    ("200989", "lider-pompeia"),
    ("201721", "lider-herculandia"),
    ("201721", "lider-pompeia"),
    ("203059", "lider-herculandia"),
    ("203059", "lider-pompeia"),
    ("58230", "lider-pompeia"),
]

with transaction.atomic():
    run, created = CollectionRun.objects.get_or_create(
        idempotency_key="reprocessamento-perdas-v2-final",
        defaults={"kind": CollectionRun.Kind.DISCOVERY, "totals": {"purpose": "perdas_historicas"}},
    )
    if created:
        stamp_run(run)
        for erp, market in keys:
            mapping = Mapping.objects.get(product__erp_code=erp, retailer__slug=market)
            if mapping.status == Mapping.Status.CONFIRMED:
                continue
            CollectionJob.objects.create(
                run=run, kind=CollectionJob.Kind.DISCOVERY, product=mapping.product,
                retailer=mapping.retailer, mapping=mapping, priority=30,
                idempotency_key=f"{run.pk}:perdas:{mapping.pk}",
            )
        print("Rodada", run.pk, "jobs", run.jobs.count())
    else:
        print("Rodada existente", run.pk)
