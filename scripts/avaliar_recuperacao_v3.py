"""Execute via manage.py shell. Gold labels are used only for evaluation."""

import csv
import hashlib
import json
from collections import Counter, defaultdict

from rapidfuzz import fuzz, process

from pricing.management.commands.recuperar_precos_v3 import exact_identity
from pricing.models import CatalogItem, MasterProduct, Retailer
from pricing.normalization import normalize_description

with open("/tmp/v3-gold.csv", newline="", encoding="utf-8") as stream:
    labels = list(csv.DictReader(stream))
products = {p.erp_code: p for p in MasterProduct.objects.all()}
markets = {r.slug: r for r in Retailer.objects.all()}
catalogs = {}
metrics = defaultdict(Counter)
details = []
for label in labels:
    erp, slug = label["produto_erp"], label["mercado"]
    # All occurrences of one ERP stay in the same split.
    split = "teste" if hashlib.sha256(erp.encode()).digest()[0] % 2 else "treino"
    if split != "teste":
        continue
    if erp not in products or slug not in markets:
        continue
    if slug not in catalogs:
        items = list(CatalogItem.objects.filter(retailer=markets[slug]))
        catalogs[slug] = (
            {c.pk: normalize_description(c.name) for c in items},
            {c.pk: c for c in items},
        )
    names, items = catalogs[slug]
    product = products[erp]
    ranked = process.extract(
        normalize_description(product.description), names, scorer=fuzz.token_sort_ratio, limit=40
    )
    expected = label["external_id_ou_url"].strip().rstrip("/")
    rank = next(
        (
            i
            for i, (_, _, pk) in enumerate(ranked, 1)
            if expected in {items[pk].external_id, items[pk].product_url.rstrip("/")}
        ),
        None,
    )
    counts = metrics[slug]
    counts["casos"] += 1
    for k in (4, 10, 40):
        counts[f"acertos_top{k}"] += int(rank is not None and rank <= k)
    # Precision is measured only where a candidate has an independent label.
    if ranked:
        first = items[ranked[0][2]]
        if exact_identity(product.description, first.name):
            counts["exatos_avaliados"] += 1
            counts["exatos_rotulados_corretos"] += int(rank == 1)
    details.append({"erp": erp, "filial": slug, "posicao": rank})
print(
    json.dumps(
        {
            "metodo": "texto local sem referências; teste separado por ERP",
            "limitacao": "Gabarito contém apenas positivos, sem rótulos independentes de similares.",
            "metricas": metrics,
            "casos": details,
        },
        ensure_ascii=False,
    )
)
