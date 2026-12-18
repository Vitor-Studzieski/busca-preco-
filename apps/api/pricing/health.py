import os
from pathlib import Path

from django.utils import timezone

from .connectors import ConnectorError, get_connector
from .connectors.tauste_feed import load_feed
from .models import ConnectorHealth, RetailerNetworkState


def connector_status(retailer):
    health, _ = ConnectorHealth.objects.get_or_create(retailer=retailer)
    mode = os.getenv("TAUSTE_MODE", "feed") if retailer.connector_key == "tauste" else "public"
    network = RetailerNetworkState.objects.filter(retailer=retailer).first()
    result = {
        "verified": retailer.verified,
        "verified_reason": health.verified_reason,
        "mode": mode,
        "source_freshness": health.source_freshness,
        "last_error": health.last_error or (network.last_error if network else ""),
        "last_success_at": health.last_success_at or (network.last_success_at if network else None),
        "paused_until": network.paused_until if network else None,
        "last_http": network.last_http_status if network else None,
    }
    if mode == "feed":
        path = Path(os.getenv("TAUSTE_FEED", "/feeds/tauste-marilia.json"))
        result["feed_exists"] = path.is_file()
        try:
            rows = load_feed()
            from datetime import datetime

            result["source_freshness"] = datetime.fromisoformat(
                next(iter(rows.values())).evidence["observed_at"]
            )
            result["feed_valid"] = True
        except ConnectorError as error:
            result["feed_valid"] = False
            result["last_error"] = str(error)
    return result


def verify_connector(retailer):
    health, _ = ConnectorHealth.objects.get_or_create(retailer=retailer)
    status = connector_status(retailer)
    try:
        if status["mode"] == "feed":
            if not status["feed_valid"]:
                raise ConnectorError(status["last_error"])
        elif retailer.connector_key == "confianca":
            from .catalog_sources import CatalogSource

            source = CatalogSource(retailer)
            page = next(source.iter_catalog())
            if not page.items:
                raise ConnectorError("Mapa de Marília sem produtos.")
            body, _, _ = source.connector.http.get(page.items[0].product_url)
            if not source.connector._verify_store_context(body):
                raise ConnectorError("Detalhe sem identidade de Marília.")
        else:
            candidates = get_connector(retailer.connector_key).search_candidates(
                retailer, "Toddynho", limit=5
            )
            if not candidates:
                raise ConnectorError("A consulta de saúde não retornou produtos.")
    except ConnectorError as error:
        health.verified = False
        health.verified_reason = str(error)[:200]
        health.last_error = str(error)[:500]
    else:
        health.verified = True
        health.verified_reason = (
            "Sitemap e detalhe de Marília validados. Busca proibida por robots.txt."
            if retailer.connector_key == "confianca"
            else "Consulta de saúde validada"
        )
        health.last_error = ""
        health.last_success_at = timezone.now()
    health.mode = status["mode"]
    health.source_freshness = status["source_freshness"]
    health.save()
    retailer.verified = health.verified
    retailer.checked_at = timezone.now()
    retailer.save(update_fields=["verified", "checked_at", "updated_at"])
    return connector_status(retailer)
