"""Measure the same cells returned to the list, including stock and alternatives."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from django.utils import timezone
from pricing.comparison import price_cell
from pricing.models import ListItem, Mapping, Retailer

products = set(ListItem.objects.filter(product_list_id=1, active=True, product__active=True)
               .values_list("product_id", flat=True))
markets = list(Retailer.objects.filter(active=True))
mappings = {(m.product_id, m.retailer_id): m for m in Mapping.objects.filter(
    product_id__in=products, retailer__in=markets).select_related(
    "product", "retailer", "current_price__observation")}
stats = defaultdict(Counter)
rows = []
now = timezone.now()
for (pid, rid), mapping in mappings.items():
    cell = price_cell(mapping, mapping.retailer, product=mapping.product, now=now)
    exact = cell["state"] == "comparavel" and cell.get("equivalence") == "exato"
    similar = bool(cell.get("correlacao_auditada"))
    unknown = cell["state"] == "estoque_desconhecido" or bool(cell.get("oferta_estoque_desconhecido"))
    c = stats[mapping.retailer.slug]
    c["pares"] += 1
    c["exatos_disponiveis"] += int(exact)
    c["similares_disponiveis"] += int(similar)
    c["exatos_ou_similares"] += int(exact or similar)
    c["anunciados_estoque_desconhecido"] += int(unknown)
    c["sem_preco_disponivel"] += int(not (exact or similar))
    rows.append({"erp": mapping.product.erp_code, "filial": mapping.retailer.slug,
                 "estado": cell["state"], "exato": exact, "similar": similar,
                 "estoque_desconhecido": unknown})
for c in stats.values():
    c["percentual_exatos"] = round(c["exatos_disponiveis"] / len(products) * 100, 1)
    c["percentual_com_similares"] = round(c["exatos_ou_similares"] / len(products) * 100, 1)
print(json.dumps({"medido_em": now.isoformat(), "denominador": len(products),
                  "filiais": stats, "pares": rows}, ensure_ascii=False))
