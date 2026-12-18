import csv
import sys
from decimal import Decimal

from pricing.models import ListItem, Mapping, Retailer

writer = csv.writer(sys.stdout)
writer.writerow(
    [
        "erp",
        "produto",
        "mercado",
        "relacao",
        "produto_encontrado",
        "valor_do_item",
        "unidade",
        "consultado_em",
        "url",
        "observacao",
    ]
)
markets = list(Retailer.objects.filter(active=True).order_by("id"))
mappings = {
    (m.product_id, m.retailer_id): m
    for m in Mapping.objects.filter(retailer__active=True).select_related(
        "product", "retailer", "current_price__observation"
    )
}
for item in (
    ListItem.objects.filter(product_list_id=1, active=True, product__active=True)
    .select_related("product")
    .order_by("position", "id")
):
    for market in markets:
        mapping = mappings.get((item.product_id, market.pk))
        result = mapping.evidence.get("correlacao_llama", {}) if mapping else {}
        kind = result.get("tipo", "pendente")
        price = result.get("preco")
        if price:
            price = str(Decimal(price))
        writer.writerow(
            [
                item.product.erp_code,
                item.product.description,
                market.slug,
                kind,
                result.get("nome", ""),
                price or "",
                result.get("unidade", ""),
                result.get("consultado_em", ""),
                result.get("url", ""),
                result.get("motivo") or result.get("preco_status", ""),
            ]
        )
