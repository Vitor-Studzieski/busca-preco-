import hashlib
import json
from collections import Counter, defaultdict
from types import SimpleNamespace

from pricing.models import GroundTruth, Mapping
from pricing.catalog_engine import evaluate, retrieve_by_queries
from pricing.decision_policy import default_preference
from pricing.normalization import normalize_description


def rank_sample(mapping):
    value = f"amostra-cega-v2:{mapping.product.erp_code}:{mapping.retailer.slug}"
    return hashlib.sha256(value.encode()).hexdigest()


def clean_url(url):
    return (url or "").strip().rstrip("/")


def heldout_candidates(truth):
    product = SimpleNamespace(
        description=truth.product.description,
        brand=truth.product.brand,
        eans=SimpleNamespace(values_list=lambda *args, **kwargs: []),
    )
    items = retrieve_by_queries(
        truth.retailer, [normalize_description(product.description)], (), limit=15
    )
    ranked = [(item, evaluate(product, item)) for item in items]
    ranked.sort(key=lambda pair: (
        not pair[1]["vetoes"], pair[1]["gtin"],
        default_preference(product.description, pair[0].name), pair[1]["score"],
    ), reverse=True)
    return [item for item, _ in ranked[:5]]


recall = defaultdict(Counter)
for truth in GroundTruth.objects.filter(split="teste", label="igual").select_related("retailer", "product"):
    counts = recall[truth.retailer.slug]
    counts["casos"] += 1
    candidates = heldout_candidates(truth)
    if clean_url(truth.url) in {clean_url(candidate.product_url) for candidate in candidates}:
        counts["acertos"] += 1

truth_by_url = {
    (t.product_id, t.retailer_id, clean_url(t.url)): t.label
    for t in GroundTruth.objects.filter(split="teste")
}
markets = defaultdict(list)
for mapping in Mapping.objects.filter(status="confirmado", method__in=["automatico", "gtin"]).select_related(
    "product", "retailer"
):
    markets[mapping.retailer.slug].append(mapping)

precision = {}
sample = []
for market, mappings in markets.items():
    selected = sorted(mappings, key=rank_sample)[:30]
    counts = Counter(amostra=len(selected), revisados=0, corretos=0)
    for mapping in selected:
        label = truth_by_url.get((mapping.product_id, mapping.retailer_id, clean_url(mapping.product_url)))
        if label:
            counts["revisados"] += 1
            counts["corretos"] += int(label == "igual")
        sample.append({
            "codigo_erp": mapping.product.erp_code,
            "mercado": market,
            "produto": mapping.product.description,
            "candidato": mapping.catalog_name,
            "url": mapping.product_url,
            "rotulo": "",
            "autor": "",
        })
    precision[market] = dict(counts)

print(json.dumps({"recall_top5": recall, "precisao_amostra": precision, "amostra_cega": sample}, ensure_ascii=False))
