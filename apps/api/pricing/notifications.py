"""Optional aggregate morning digest. No automatic outbound messages by default."""

import logging
import os
from urllib.parse import urlsplit

import httpx
from django.utils import timezone

from .comparison import comparison_row
from .models import AutomationPlan, ListItem, Retailer


def digest():
    shops = list(Retailer.objects.filter(active=True))
    items = (
        ListItem.objects.filter(active=True, product__active=True, product_list__archived=False)
        .select_related("product")
        .prefetch_related(
            "product__mappings__retailer", "product__mappings__current_price__observation"
        )
    )
    gaps = {}
    products = set()
    for item in items:
        if item.product_id in products:
            continue
        products.add(item.product_id)
        row = comparison_row(item, shops)
        diffs = [
            cell["difference_percent"]
            for cell in row["cells"]
            if cell["difference_percent"] is not None
        ]
        if diffs:
            gaps[item.product_id] = max(diffs)
    return {
        "date": str(timezone.localdate()),
        "products": len(products),
        "comparable": len(gaps),
        "above": sum(n > 0 for n in gaps.values()),
        "below": sum(n < 0 for n in gaps.values()),
        "equal": sum(n == 0 for n in gaps.values()),
        "above_10": sum(n > 10 for n in gaps.values()),
    }


def send_digest():
    url = os.getenv("ALERTA_WEBHOOK_URL", "")
    if os.getenv("ALERTA_ATIVO") != "1" or urlsplit(url).scheme != "https":
        return
    day = timezone.localdate()
    if AutomationPlan.objects.filter(pk=1, last_digest=day).exists():
        return
    try:
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
            client.post(
                url, json=digest(), headers={"Idempotency-Key": f"pompeia-{day}"}
            ).raise_for_status()
    except httpx.HTTPError:
        logging.warning("Falha ao entregar o resumo comercial.")
        return
    AutomationPlan.objects.update_or_create(pk=1, defaults={"last_digest": day})
