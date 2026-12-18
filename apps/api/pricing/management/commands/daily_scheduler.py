import logging
import time
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, close_old_connections
from django.utils import timezone

from pricing.worker import schedule_daily_collection

DEFAULT = "05:00,08:00,11:00,15:00,18:00,23:00"
MODES = {
    "08:00": "retry",
    "11:00": "prices",
    "15:00": "prices",
    "18:00": "prices",
    "23:00": "discover",
}


def latest_slot(now, schedule):
    slots = []
    for value in schedule.split(","):
        try:
            at = datetime.strptime(value.strip(), "%H:%M").time()
        except ValueError as error:
            raise CommandError("Informe horários HH:MM separados por vírgula.") from error
        slot = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        slots.append(slot if slot <= now else slot - timedelta(days=1))
    slot = max(slots)
    return slot, MODES.get(slot.strftime("%H:%M"), "full") if len(slots) > 1 else "full"


class Command(BaseCommand):
    help = "Agenda ciclos no horário local e recupera o último ciclo ao reiniciar."

    def handle(self, *args, **options):
        from pathlib import Path

        from django.core.files import File
        from rest_framework.exceptions import ValidationError

        from pricing.insights import import_metadata, slots
        from pricing.notifications import send_digest
        from pricing.reports import archive_reports

        last = archived = seen = attempted = None
        source = Path("/feeds/cadastro.csv")
        while True:
            close_old_connections()
            try:
                now = timezone.localtime()
                try:
                    if source.is_file() and source.stat().st_mtime_ns != seen:
                        seen = source.stat().st_mtime_ns
                        with source.open("rb") as handle:
                            result = import_metadata(File(handle))
                        self.stdout.write(f"Cadastro automático: {result}")
                except (ValidationError, OSError):
                    logging.exception("Falha no cadastro complementar")
                plan = slots()
                slot, _ = latest_slot(now, ",".join(item["time"] for item in plan))
                if slot != last:
                    mode = next(i["mode"] for i in plan if i["time"] == slot.strftime("%H:%M"))
                    run = schedule_daily_collection(now=slot, mode=mode)
                    self.stdout.write(f"Ciclo {slot} ({mode}), execução {run.pk}")
                    last = slot
                if now.hour >= 8 and attempted != (now.date(), now.hour):
                    attempted = (now.date(), now.hour)
                    send_digest()
                if now.hour >= 19 and archived != now.date():
                    archive_reports(now.date())
                    archived = now.date()
            except DatabaseError:
                logging.exception("Erro ao agendar ciclo")
            time.sleep(30)
