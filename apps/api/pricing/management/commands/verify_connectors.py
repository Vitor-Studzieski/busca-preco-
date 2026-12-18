from django.core.management.base import BaseCommand

from pricing.health import verify_connector
from pricing.models import Retailer, RetailerNetworkState


class Command(BaseCommand):
    help = "Verifica as fontes públicas ou o feed autorizado de cada unidade."

    def add_arguments(self, parser):
        parser.add_argument("--mercado")

    def handle(self, *args, **options):
        markets = Retailer.objects.filter(active=True)
        if options["mercado"]:
            markets = markets.filter(slug=options["mercado"])
        for market in markets:
            state = RetailerNetworkState.objects.filter(retailer=market).first()
            if state and state.is_paused:
                self.stdout.write(f"{market.slug}: rede pausada")
                continue
            result = verify_connector(market)
            self.stdout.write(f"{market.slug}: {result}")
