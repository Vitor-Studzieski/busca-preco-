from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pricing.models import CellState, CollectionJob, CollectionRun
from pricing.queue_policy import stamp_run


class Command(BaseCommand):
    help = "Continua pendências em nova rodada com versões fixas."

    def add_arguments(self, parser):
        parser.add_argument("--run", type=int, required=True)
        parser.add_argument("--gravar", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        parent = CollectionRun.objects.select_for_update().get(pk=options["run"])
        key = f"continuacao-v2:{parent.pk}"
        if CollectionRun.objects.filter(idempotency_key=key).exists():
            raise CommandError("Esta rodada já possui continuação.")
        pending = list(
            parent.jobs.select_for_update().filter(
                status__in=[
                    CollectionJob.Status.QUEUED,
                    CollectionJob.Status.RETRY,
                    CollectionJob.Status.LEASED,
                ]
            )
        )
        if not options["gravar"]:
            self.stdout.write(f"{len(pending)} jobs pendentes. Nenhuma alteração.")
            return
        if not pending:
            raise CommandError("Não há pendências para continuar.")
        run = CollectionRun.objects.create(
            kind=parent.kind,
            product_list=parent.product_list,
            started_by=parent.started_by,
            idempotency_key=key,
            totals={
                "parent_run": parent.pk,
                "cached_only": parent.totals.get("cached_only", False),
                "refresh_prices": parent.totals.get("refresh_prices", False),
            },
        )
        stamp_run(run)
        for job in pending:
            CollectionJob.objects.create(
                run=run,
                kind=job.kind,
                product_id=job.product_id,
                retailer_id=job.retailer_id,
                mapping_id=job.mapping_id,
                priority=job.priority,
                idempotency_key=f"{run.pk}:continuacao:{job.pk}",
            )
            cell = CellState.objects.filter(
                run=parent, product_id=job.product_id, retailer_id=job.retailer_id
            ).first()
            if cell:
                CellState.objects.get_or_create(
                    run=run,
                    product_id=job.product_id,
                    retailer_id=job.retailer_id,
                    defaults={
                        "state": CellState.State.PARTIAL,
                        "reason_code": "continuacao",
                        "evidence": cell.evidence,
                        "price_observation_id": cell.price_observation_id,
                    },
                )
        parent.jobs.filter(pk__in=[job.pk for job in pending]).update(
            status=CollectionJob.Status.DEFERRED,
            lease_until=None,
            error_code="continuacao_versao",
            error_message=f"Continuado na rodada {run.pk}.",
        )
        parent.totals = {**parent.totals, "continued_by": run.pk}
        parent.status = CollectionRun.Status.PARTIAL
        parent.finished_at = timezone.now()
        parent.save(update_fields=["totals", "status", "finished_at"])
        self.stdout.write(f"Rodada {run.pk}: {len(pending)} jobs transferidos de {parent.pk}.")
