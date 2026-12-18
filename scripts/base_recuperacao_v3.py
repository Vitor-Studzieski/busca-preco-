"""Snapshot the application's current comparison before applying V3 decisions."""
import json

from pricing.comparison import comparable_observation, fresh_audited_correlation
from pricing.models import ListItem, Mapping

ids = ListItem.objects.filter(product_list_id=1, active=True, product__active=True).values("product_id")
rows = []
for m in Mapping.objects.filter(product_id__in=ids, retailer__active=True).select_related(
    "product", "retailer", "current_price__observation"
):
    o = comparable_observation(m)
    a = fresh_audited_correlation(m.evidence.get("correlacao_auditada"), m.retailer)
    rows.append({"erp": m.product.erp_code, "filial": m.retailer.slug,
                 "exato": bool(o and m.equivalence == Mapping.Equivalence.EXACT),
                 "similar": bool(a), "id_exato": m.external_id if o else None,
                 "preco_exato": str(o.regular_price) if o else None})
print(json.dumps(rows, ensure_ascii=False))
