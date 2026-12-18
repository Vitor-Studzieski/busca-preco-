from datetime import timedelta
from xml.etree.ElementTree import ParseError

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .catalog_engine import index_page
from .catalog_sources import CatalogSource
from .connectors import ConnectorError
from .models import CatalogSyncRun


def enqueue_sync(retailer):
    if not retailer.verified:
        raise ValueError("Conector não verificado.")
    existing = CatalogSyncRun.objects.filter(
        retailer=retailer, status__in=["na_fila", "executando", "dividida"]
    ).first()
    if existing:
        return existing
    return CatalogSyncRun.objects.create(retailer=retailer, strategy="catalogo", status="na_fila")


def process_sync_page(*, run_ids=None):
    with transaction.atomic():
        now = timezone.now()
        runs = CatalogSyncRun.objects.all()
        if run_ids is not None:
            runs = runs.filter(pk__in=run_ids)
        ready = Q(cursor__retry_at__isnull=True) | Q(cursor__retry_at__lte=now.isoformat())
        run = runs.select_for_update(skip_locked=True).filter(ready, status="na_fila").first()
        if run is None:
            run = (
                runs.select_for_update(skip_locked=True)
                .filter(status="executando", lease_until__lt=now)
                .first()
            )
        if run is None:
            return False
        run.status = "executando"
        run.lease_until = now + timedelta(minutes=5)
        run.save(update_fields=["status", "lease_until"])
    source = None
    try:
        source = CatalogSource(run.retailer)
        page = next(source.iter_catalog(run.cursor))
        items = index_page(run.retailer, page.items)
        run.seen_items.add(*items)
        run.cursor = page.cursor
        run.pages_read += int(not page.cursor.get("done") or bool(page.items))
        run.cursor.pop("retry_at", None)
        run.cursor.pop("retry_attempt", None)
        run.items_seen_unique = run.seen_items.count()
        run.stop_reason = page.reason
        if page.cursor.get("done"):
            run.status = "completa" if page.complete else "parcial"
            run.finished_at = timezone.now()
        else:
            run.status = "na_fila"
    except (ConnectorError, StopIteration, ValueError, ParseError) as error:
        attempt = int(run.cursor.get("retry_attempt", 0))
        if isinstance(error, ConnectorError) and error.retryable and attempt < 5:
            delay = 15 * (2**attempt)
            run.cursor = {
                **run.cursor,
                "retry_attempt": attempt + 1,
                "retry_at": (timezone.now() + timedelta(seconds=delay)).isoformat(),
            }
            run.retries += 1
            run.status = "na_fila"
            run.stop_reason = error.code
        else:
            run.status = "parcial"
            run.stop_reason = str(error)[:160] or "fonte_interrompida"
            run.finished_at = timezone.now()
    if source:
        run.http_requests += getattr(getattr(source.connector, "http", None), "request_count", 0)
    run.lease_until = None
    run.save()
    return True
