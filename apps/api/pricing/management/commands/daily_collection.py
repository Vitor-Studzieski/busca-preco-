from django.core.management.base import BaseCommand

from pricing.worker import schedule_daily_collection


class Command(BaseCommand):
    help = "Agenda a coleta diária idempotente de preços mapeados."

    def handle(self, *args, **options):
        run = schedule_daily_collection()
        self.stdout.write(
            self.style.SUCCESS(
                f"Execução diária {run.pk} ({run.status}): "
                f"{run.jobs.count()} coleta(s) enfileirada(s)."
            )
        )
