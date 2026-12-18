import csv
import sys
from pricing.models import CurrentPrice

writer = csv.writer(sys.stdout)
writer.writerow(["erp", "produto", "preco", "observado_em", "origem", "metodo", "url", "rodada", "hash_resposta"])
for current in CurrentPrice.objects.filter(mapping__retailer__slug="tauste-marilia").select_related(
    "mapping__product", "observation"
):
    mapping, observation = current.mapping, current.observation
    writer.writerow([
        mapping.product.erp_code, mapping.product.description, observation.regular_price,
        observation.observed_at.isoformat(), observation.source, mapping.method,
        observation.product_url, observation.run_id, observation.response_hash,
    ])
