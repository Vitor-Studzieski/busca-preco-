from django.core.management.base import BaseCommand, CommandError

from pricing.catalog_sync import enqueue_sync, process_sync_page
from pricing.models import Retailer


class Command(BaseCommand):
    help = "Agenda ou executa a sincronização retomável dos catálogos."

    def add_arguments(self, parser):
        parser.add_argument("--mercado", action="append")
        parser.add_argument("--execute", action="store_true")

    def handle(self, *args, **options):
        markets = Retailer.objects.filter(active=True)
        if options["mercado"]:
            markets = markets.filter(slug__in=options["mercado"])
        if not markets.exists():
            raise CommandError("Mercado ativo não encontrado.")
        runs = [enqueue_sync(market) for market in markets if market.verified]
        if options["execute"]:
            from time import sleep

            run_ids = [run.pk for run in runs]
            while any(run.status in {"na_fila", "executando"} for run in runs):
                if not process_sync_page(run_ids=run_ids):
                    sleep(1)
                for run in runs:
                    run.refresh_from_db()
        for run in runs:
            self.stdout.write(f"{run.retailer.slug}: {run.status} {run.stop_reason}")
        for market in markets.filter(verified=False):
            self.stdout.write(f"{market.slug}: conector não verificado")
