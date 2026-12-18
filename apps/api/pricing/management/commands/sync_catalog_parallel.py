from concurrent.futures import ThreadPoolExecutor
from time import sleep

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, transaction
from django.utils import timezone

from pricing.catalog_sync import process_sync_page
from pricing.models import CatalogSyncRun, MasterProduct
from pricing.normalization import normalize_description


class Command(BaseCommand):
    help = "Retoma uma varredura por termos em partes com cadência compartilhada."

    def add_arguments(self, parser):
        parser.add_argument("--run-id", type=int, required=True)
        parser.add_argument("--workers", type=int, default=5)

    def handle(self, *args, **options):
        workers = max(1, min(options["workers"], 8))
        with transaction.atomic():
            root = CatalogSyncRun.objects.select_for_update().get(pk=options["run_id"])
            if root.status in {"dividida", "parcial"} and root.cursor.get("parts"):
                part_ids = root.cursor["parts"]
                if root.status == "parcial":
                    unfinished = [
                        part.pk
                        for part in CatalogSyncRun.objects.filter(pk__in=part_ids, status="parcial")
                        if not part.cursor.get("done")
                    ]
                    CatalogSyncRun.objects.filter(pk__in=unfinished).update(
                        status="na_fila", finished_at=None
                    )
                    root.status = "dividida"
                    root.save(update_fields=["status"])
            else:
                if root.status not in {"na_fila", "executando", "parcial"}:
                    raise CommandError("Rodada não retomável.")
                cursor = dict(root.cursor)
                if cursor.get("strategy") != "terms" or cursor.get("done"):
                    raise CommandError("A rodada precisa de um cursor de termos pendente.")
                terms = dict.fromkeys(
                    normalize_description(name)
                    for name in MasterProduct.objects.filter(active=True)
                    .order_by("erp_code")
                    .values_list("description", flat=True)
                )
                start, end = int(cursor.get("term", 0)), len(terms)
                width = max(1, (end - start + workers - 1) // workers)
                part_ids = []
                for lower in range(start, end, width):
                    upper = min(end, lower + width)
                    part_cursor = (
                        {**cursor, "end_term": upper}
                        if lower == start
                        else {"strategy": "terms", "term": lower, "end_term": upper}
                    )
                    part = CatalogSyncRun.objects.create(
                        retailer=root.retailer,
                        strategy="catalogo_parte",
                        status="na_fila",
                        cursor=part_cursor,
                    )
                    part_ids.append(part.pk)
                root.cursor = {
                    "parts": part_ids,
                    "end_term": end,
                    "base": [root.pages_read, root.http_requests, root.retries],
                }
                root.status = "dividida"
                root.lease_until = None
                root.save(update_fields=["cursor", "status", "lease_until"])
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(self.process_parts, part_ids) for _ in range(workers)]
            for future in futures:
                future.result()
        with transaction.atomic():
            root.refresh_from_db()
            parts = list(CatalogSyncRun.objects.filter(pk__in=part_ids))
            if any(part.status in {"na_fila", "executando"} for part in parts):
                raise CommandError("Partes ainda em execução. Retome este comando.")
            for part in parts:
                root.seen_items.add(*part.seen_items.all())
            base = root.cursor.get("base", [root.pages_read, root.http_requests, root.retries])
            root.pages_read = base[0] + sum(part.pages_read for part in parts)
            root.http_requests = base[1] + sum(part.http_requests for part in parts)
            root.retries = base[2] + sum(part.retries for part in parts)
            root.items_seen_unique = root.seen_items.count()
            complete_terms = all(
                part.cursor.get("done") and part.stop_reason == "cobertura_limitada_a_termos"
                for part in parts
            )
            root.stop_reason = (
                "cobertura_limitada_a_termos" if complete_terms else "paginas_pendentes"
            )
            root.cursor = {
                "strategy": "terms",
                "term": max(part.cursor.get("end_term", 0) for part in parts),
                "done": complete_terms,
                "parts": part_ids,
                "base": base,
                "end_term": max(part.cursor.get("end_term", 0) for part in parts),
            }
            root.status = "parcial"
            root.finished_at = timezone.now()
            root.save()
        self.stdout.write(f"Rodada {root.pk}: {root.status} {root.stop_reason}")

    @staticmethod
    def process_parts(part_ids):
        while True:
            close_old_connections()
            if process_sync_page(run_ids=part_ids):
                continue
            if not CatalogSyncRun.objects.filter(
                pk__in=part_ids, status__in=["na_fila", "executando"]
            ).exists():
                break
            sleep(1)
        close_old_connections()
