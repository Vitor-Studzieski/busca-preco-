import csv
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from pricing.comparison import comparable_observation
from pricing.models import ListItem, Mapping, Retailer

now = timezone.now()
cutoff = now - timedelta(hours=24)
products = list(
    ListItem.objects.filter(product_list_id=1, active=True, product__active=True).select_related(
        "product"
    )
)
markets = list(Retailer.objects.filter(active=True).order_by("id"))
mappings = {
    (m.product_id, m.retailer_id): m
    for m in Mapping.objects.filter(retailer__active=True).select_related(
        "product", "retailer", "current_price__observation"
    )
}
writer = csv.writer(sys.stdout)
writer.writerow(
    [
        "erp",
        "mercado",
        "produto",
        "observacao_atual_id",
        "preco_bruto",
        "data_observacao",
        "status_observacao",
        "origem",
        "preco_exato_app",
        "tipo_sugestao",
        "preco_sugestao",
        "data_sugestao",
        "sugestao_recente",
        "url_sugestao",
        "produto_sugestao",
    ]
)
counts = defaultdict(Counter)
for item in products:
    for market in markets:
        mapping = mappings.get((item.product_id, market.pk))
        obs = getattr(getattr(mapping, "current_price", None), "observation", None)
        app_obs = comparable_observation(mapping) if mapping else None
        suggestion = mapping.evidence.get("correlacao_llama", {}) if mapping else {}
        price = suggestion.get("preco")
        try:
            at = datetime.fromisoformat(suggestion.get("consultado_em", ""))
            recent = bool(
                price and Decimal(str(price)) > 0 and timezone.is_aware(at) and cutoff <= at <= now
            )
        except (ValueError, TypeError, InvalidOperation):
            recent = False
        kind = suggestion.get("tipo", "pendente")
        counts[market.slug]["total"] += 1
        counts[market.slug]["exato_app"] += bool(app_obs)
        counts[market.slug]["bruto_recente"] += bool(
            obs
            and obs.source == "automatico"
            and obs.status == "sucesso"
            and obs.regular_price
            and obs.availability != "indisponivel"
            and cutoff <= obs.observed_at <= now
        )
        counts[market.slug]["sugestao_recente"] += recent and kind in ("correlato", "parecido")
        counts[market.slug]["sugestao_antiga"] += (
            bool(price) and not recent and kind in ("correlato", "parecido")
        )
        writer.writerow(
            [
                item.product.erp_code,
                market.slug,
                item.product.description,
                obs.pk if obs else "",
                obs.regular_price if obs else "",
                obs.observed_at.isoformat() if obs else "",
                obs.status if obs else "",
                obs.source if obs else "",
                app_obs.regular_price if app_obs else "",
                kind,
                price or "",
                suggestion.get("consultado_em", ""),
                recent,
                suggestion.get("url", ""),
                suggestion.get("nome", ""),
            ]
        )
print(f"Auditoria em {now.isoformat()} | {dict(counts)}", file=sys.stderr)
