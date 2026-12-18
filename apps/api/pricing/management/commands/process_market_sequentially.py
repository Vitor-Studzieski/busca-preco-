import uuid
from concurrent.futures import ThreadPoolExecutor
from time import sleep

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from pricing.models import CollectionJob, CollectionRun, ListItem, Mapping, ProductList, Retailer
from pricing.states import initialize_cells
from pricing.worker import _refresh_run, process_one_job


class Command(BaseCommand):
    help = "Executa a descoberta e a coleta pelo motor compartilhado."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, required=True)
        parser.add_argument("--retailer-id", type=int)
        parser.add_argument("--product-id", type=int)
        parser.add_argument("--from-retailer-id", type=int, default=0)
        parser.add_argument("--limit", type=int)
        parser.add_argument("--start-after", type=int, default=0)
        parser.add_argument("--deep", action="store_true")
        parser.add_argument("--cached-only", action="store_true")
        parser.add_argument("--refresh-prices", action="store_true")
        parser.add_argument("--resume-run", type=int)
        parser.add_argument("--concurrency", type=int, default=1)

    def handle(self, *args, **options):
        product_list = ProductList.objects.filter(pk=options["list_id"], archived=False).first()
        if not product_list:
            raise CommandError("Lista ativa não encontrada.")
        if options["resume_run"]:
            run = CollectionRun.objects.filter(
                pk=options["resume_run"],
                product_list=product_list,
                kind=CollectionRun.Kind.DISCOVERY,
                status__in=[CollectionRun.Status.QUEUED, CollectionRun.Status.RUNNING],
            ).first()
            if not run:
                raise CommandError("Rodada retomável não encontrada para esta lista.")
            self.process_run(run, options["concurrency"])
            return
        markets = Retailer.objects.filter(active=True, pk__gte=options["from_retailer_id"])
        if options["retailer_id"]:
            markets = markets.filter(pk=options["retailer_id"])
        items = ListItem.objects.filter(
            product_list=product_list,
            active=True,
            product__active=True,
            product_id__gt=options["start_after"],
        )
        if options["product_id"]:
            items = items.filter(product_id=options["product_id"])
        ids = list(
            items.order_by("position", "id").values_list("product_id", flat=True)[
                : options["limit"]
            ]
        )
        market_config = dict(markets.values_list("pk", "verified"))
        market_ids = list(market_config)
        if not market_ids:
            raise CommandError("Mercado ativo não encontrado.")
        run = CollectionRun.objects.create(
            kind=CollectionRun.Kind.DISCOVERY,
            product_list=product_list,
            idempotency_key=f"sequential:{uuid.uuid4()}",
            totals={
                "cached_only": options["cached_only"],
                "refresh_prices": options["refresh_prices"],
            },
        )
        initialize_cells(run, ids, market_ids)
        for product_id in ids:
            for retailer_id in market_ids:
                mapping, _ = Mapping.objects.get_or_create(
                    product_id=product_id, retailer_id=retailer_id
                )
                CollectionJob.objects.create(
                    run=run,
                    mapping=mapping,
                    product_id=product_id,
                    retailer_id=retailer_id,
                    kind=CollectionJob.Kind.DISCOVERY,
                    idempotency_key=f"{run.pk}:{mapping.pk}:discover",
                    priority=10
                    if mapping.status == Mapping.Status.CONFIRMED
                    else 8
                    if not market_config[retailer_id]
                    else 0,
                )
        self.process_run(run, options["concurrency"])

    def process_run(self, run, concurrency):
        with ThreadPoolExecutor(max_workers=max(1, min(concurrency, 8))) as executor:
            futures = [
                executor.submit(self.process_jobs, run.pk)
                for _ in range(max(1, min(concurrency, 8)))
            ]
            for future in futures:
                future.result()
        _refresh_run(run.pk)
        run.refresh_from_db()
        self.stdout.write(f"Rodada {run.pk}: {run.status} — {run.totals}")

    @staticmethod
    def process_jobs(run_id):
        while True:
            close_old_connections()
            if process_one_job(run_id=run_id):
                continue
            jobs = CollectionJob.objects.filter(run_id=run_id)
            retry_at = (
                jobs.filter(status=CollectionJob.Status.RETRY)
                .order_by("next_attempt_at")
                .values_list("next_attempt_at", flat=True)
                .first()
            )
            lease_until = (
                jobs.filter(status=CollectionJob.Status.LEASED)
                .order_by("lease_until")
                .values_list("lease_until", flat=True)
                .first()
            )
            wake_at = min((value for value in (retry_at, lease_until) if value), default=None)
            if wake_at is None:
                break
            sleep(max(0.1, min(1, (wake_at - timezone.now()).total_seconds())))
        close_old_connections()
