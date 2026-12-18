from dataclasses import dataclass
from decimal import Decimal

from rapidfuzz import fuzz, process

from .normalization import (
    equivalent_brand,
    normalize_description,
    normalize_gtin,
    parse_measurements,
)

NORMALIZER_VERSION = "1"
PROTECTED = frozenset(
    "zero diet light integral desnatado semi semidesnatado lactose acucar tradicional premium "
    "infantil adulto "
    "gato cachorro filhote morango chocolate baunilha uva laranja limao maracuja original "
    "refil pet vidro lata".split()
)
KNOWN_BRANDS = frozenset({"toddynho"})


@dataclass(frozen=True)
class NormalizedName:
    tokens: tuple[str, ...]
    brand: str
    measure_value: Decimal | None
    measure_unit: str
    pack_quantity: int
    total_measure: Decimal | None
    protected_tokens: tuple[str, ...]
    raw: str


def normalize_name(raw: str, brand: str = "") -> NormalizedName:
    tokens = tuple(normalize_description(raw).split())
    if not brand:
        from .auto_mapping import _identified_brands

        brands = (set(tokens) & KNOWN_BRANDS) | _identified_brands(raw)
        brand = next(iter(brands)) if len(brands) == 1 else ""
    measure = parse_measurements(raw)
    amount = measure["amount"]
    quantity = measure["units_per_pack"]
    protected = set(tokens) & PROTECTED
    if "sem" in tokens:
        protected.add("sem")
    from .normalization import MEASURE_TOKEN_RE, PACK_TOKEN_RE

    identity_text = PACK_TOKEN_RE.sub(" ", MEASURE_TOKEN_RE.sub(" ", raw.lower()))
    protected.update(
        token for token in normalize_description(identity_text).split() if token.isdigit()
    )
    return NormalizedName(
        tokens,
        normalize_description(brand),
        amount,
        measure["unit"],
        quantity,
        amount * quantity if amount is not None else None,
        tuple(sorted(protected)),
        raw,
    )


def index_candidate(retailer, candidate, *, source="search"):
    from django.utils import timezone

    from .models import CatalogItem

    if not candidate.external_id:
        return None
    existing = CatalogItem.objects.filter(
        retailer=retailer, external_id=candidate.external_id
    ).first()
    if (
        candidate.evidence.get("provisional")
        and existing
        and not existing.evidence.get("provisional")
    ):
        return existing
    normalized = normalize_name(f"{candidate.name} {candidate.measure}", candidate.brand)
    item, _ = CatalogItem.objects.update_or_create(
        retailer=retailer,
        external_id=candidate.external_id,
        defaults={
            "external_sku": candidate.external_sku,
            "external_gtin": normalize_gtin(candidate.external_gtin),
            "name": candidate.name[:300],
            "name_normalized": normalize_description(candidate.name)[:400],
            "brand": candidate.brand[:160],
            "measure_value": normalized.measure_value,
            "measure_unit": normalized.measure_unit,
            "pack_quantity": normalized.pack_quantity,
            "product_url": candidate.product_url,
            "source": source,
            "search_price_hint": candidate.observed_price,
            "evidence": candidate.evidence,
            "last_seen_at": timezone.now(),
        },
    )
    return item


def index_page(retailer, candidates):
    from django.utils import timezone

    from .models import CatalogItem

    unique = {c.external_id: c for c in candidates if c.external_id}
    existing = {
        item.external_id: item
        for item in CatalogItem.objects.filter(retailer=retailer, external_id__in=unique).only(
            "external_id", "evidence"
        )
    }
    rows = []
    for key, candidate in unique.items():
        old = existing.get(key)
        if candidate.evidence.get("provisional") and old and not old.evidence.get("provisional"):
            continue
        normalized = normalize_name(f"{candidate.name} {candidate.measure}", candidate.brand)
        rows.append(
            CatalogItem(
                retailer=retailer,
                external_id=key,
                external_sku=candidate.external_sku,
                external_gtin=normalize_gtin(candidate.external_gtin),
                name=candidate.name[:300],
                name_normalized=normalize_description(candidate.name)[:400],
                brand=candidate.brand[:160],
                measure_value=normalized.measure_value,
                measure_unit=normalized.measure_unit,
                pack_quantity=normalized.pack_quantity,
                product_url=candidate.product_url,
                source="sitemap"
                if candidate.evidence.get("provisional")
                else "feed"
                if retailer.connector_key == "tauste"
                else "search",
                search_price_hint=candidate.observed_price,
                evidence=candidate.evidence,
                last_seen_at=timezone.now(),
            )
        )
    CatalogItem.objects.bulk_create(
        rows,
        update_conflicts=True,
        unique_fields=["retailer", "external_id"],
        update_fields=[
            "external_sku",
            "external_gtin",
            "name",
            "name_normalized",
            "brand",
            "measure_value",
            "measure_unit",
            "pack_quantity",
            "product_url",
            "source",
            "search_price_hint",
            "evidence",
            "last_seen_at",
        ],
        batch_size=500,
    )
    return list(CatalogItem.objects.filter(retailer=retailer, external_id__in=unique))


def retrieve_candidates(product, retailer, *, limit=15):
    queries = [
        normalize_description(product.description),
        normalize_description(f"{product.brand} {product.description}"),
        *(normalize_description(alias) for alias in product.aliases if isinstance(alias, str)),
    ]
    from .models import Mapping

    queries.extend(
        normalize_description(name)
        for name in Mapping.objects.filter(product=product, status=Mapping.Status.CONFIRMED)
        .exclude(retailer=retailer)
        .values_list("catalog_name", flat=True)
    )
    gtins = list(product.eans.values_list("gtin14", flat=True))
    from .models import MappingCandidate

    dismissed = (
        MappingCandidate.objects.filter(product=product, retailer=retailer, dismissed=True)
        .exclude(external_id="")
        .values_list("external_id", flat=True)
    )
    return retrieve_by_queries(retailer, queries, gtins, limit=limit, dismissed=dismissed)


def retrieve_by_queries(retailer, queries, gtins=(), *, limit=15, dismissed=()):
    from django.db import connection

    from .models import CatalogItem

    items = CatalogItem.objects.filter(retailer=retailer).exclude(external_id__in=dismissed)
    exact = list(items.filter(external_gtin__in=gtins).order_by("pk")[:limit])
    if len(exact) == limit:
        return exact
    items = items.exclude(pk__in=[item.pk for item in exact])
    queries = list(dict.fromkeys(filter(None, queries)))
    remaining = limit - len(exact)
    if not queries:
        return exact
    scores = {}
    if connection.vendor == "postgresql":
        from django.contrib.postgres.search import TrigramSimilarity

        for query in queries:
            hits = (
                items.annotate(similarity=TrigramSimilarity("name_normalized", query))
                .order_by("-similarity", "pk")
                .values_list("pk", "similarity")[:remaining]
            )
            for pk, score in hits:
                scores[pk] = max(scores.get(pk, 0), score)
    else:
        names = dict(items.values_list("pk", "name_normalized"))
        for query in queries:
            for _, score, pk in process.extract(query, names, scorer=fuzz.WRatio, limit=remaining):
                scores[pk] = max(scores.get(pk, 0), score)
    ids = sorted(scores, key=lambda pk: (-scores[pk], pk))[:remaining]
    by_id = items.in_bulk(ids)
    return exact + [by_id[pk] for pk in ids if pk in by_id]


FLAVORS = frozenset(
    "morango chocolate baunilha uva laranja limao maracuja coco abacaxi banana pessego".split()
)
PACKAGES = frozenset("pet vidro lata refil sache".split())
VARIANT_GROUPS = (
    frozenset({"integral", "desnatado", "semidesnatado"}),
    frozenset({"adulto", "infantil", "filhote"}),
    frozenset({"gato", "cachorro"}),
    frozenset({"zero", "diet", "light", "tradicional", "original"}),
)


def compare_attribute(left: object, right: object) -> str:
    if not left or not right:
        return "desconhecido"
    return "igual" if left == right else "conflitante"


def compare_tokens(left: set[str], right: set[str]) -> str:
    if not left or not right or (left != right and left & right):
        return "desconhecido"
    return compare_attribute(left, right)


def evaluate(product, item) -> dict:
    from .product_specs import compare_specs, identity_tokens, specification

    master_spec = specification(
        product.description, product.brand, product.eans.values_list("gtin14", flat=True)
    )
    candidate_spec = specification(
        item.name, item.brand, [item.external_gtin] if item.external_gtin else [], item.evidence
    )
    spec_verdicts = compare_specs(master_spec, candidate_spec)
    master = normalize_name(product.description, product.brand)
    candidate = normalize_name(item.name, item.brand)
    a, b = set(master.tokens), set(candidate.tokens)
    protected_a = set(master.protected_tokens) | (a & (FLAVORS | PACKAGES))
    protected_b = set(candidate.protected_tokens) | (b & (FLAVORS | PACKAGES))
    fields = {
        "marca": "igual"
        if equivalent_brand(master.brand, candidate.brand, product.description, item.name)
        else compare_attribute(master.brand, candidate.brand),
        "medida": compare_attribute(
            (master.measure_unit, master.total_measure) if master.measure_value else None,
            (item.measure_unit, item.measure_value * item.pack_quantity)
            if item.measure_value
            else None,
        ),
        "embalagem": compare_tokens(a & PACKAGES, b & PACKAGES),
        "sabor": compare_tokens(a & FLAVORS, b & FLAVORS),
        "variante": compare_tokens(
            protected_a - FLAVORS - PACKAGES, protected_b - FLAVORS - PACKAGES
        ),
        "quantidade": compare_attribute(
            master.pack_quantity if master.measure_value or master.pack_quantity > 1 else None,
            item.pack_quantity if item.measure_value or item.pack_quantity > 1 else None,
        ),
    }
    if any(compare_tokens(a & group, b & group) == "conflitante" for group in VARIANT_GROUPS):
        fields["variante"] = "conflitante"
    elif fields["variante"] == "conflitante":
        fields["variante"] = "desconhecido"
    vetoes = []
    for field, reason in (
        ("marca", "marca_diferente"),
        ("medida", "medida_diferente"),
        ("quantidade", "embalagem_diferente"),
        ("embalagem", "formato_diferente"),
        ("sabor", "sabor_diferente"),
        ("variante", "identidade_protegida"),
    ):
        if fields[field] == "conflitante":
            vetoes.append(reason)
    gtins = set(product.eans.values_list("gtin14", flat=True))
    if gtins and item.external_gtin and item.external_gtin not in gtins:
        vetoes.append("gtin_diferente")
    for field, verdict in spec_verdicts.items():
        if verdict == "conflitante" and field in {
            "medida_unitaria",
            "quantidade",
            "medida_total",
            "sabor",
            "variante",
            "gtin",
            "unidade_venda",
        }:
            vetoes.append(f"{field}_conflitante")
    missing = (protected_a ^ protected_b) - {"sache", "pacote", "caixa", "tradicional"}
    safe = (
        not missing
        and not any(v == "conflitante" for v in spec_verdicts.values())
        and not ((set(master_spec.protected) ^ set(candidate_spec.protected)) - {"tradicional"})
        and fields["marca"] == "igual"
        and fields["medida"] == "igual"
        and fields["quantidade"] == "igual"
        and not item.evidence.get("provisional")
    )
    left, right = set(master.tokens), set(candidate.tokens)
    score = float(
        (
            fuzz.token_set_ratio(" ".join(master.tokens), " ".join(candidate.tokens))
            + fuzz.token_sort_ratio(" ".join(master.tokens), " ".join(candidate.tokens))
        )
        / 2
    )
    same_identity = bool(identity_tokens(product.description)) and identity_tokens(
        product.description
    ) == identity_tokens(item.name)
    same_measure = fields["medida"] == "igual" and fields["quantidade"] == "igual"
    same_weight_sale = (
        master_spec.sale_unit == "kg"
        and candidate_spec.sale_unit == "kg"
        and bool(item.evidence.get("unit_price_source") == "visible_price_kg")
    )
    if (
        same_identity
        and (same_measure or same_weight_sale)
        and not vetoes
        and not missing
        and not any(v == "conflitante" for v in spec_verdicts.values())
        and not item.evidence.get("provisional")
    ):
        safe = True
    if same_identity:
        score = max(score, 98.0)
    return {
        "identity_equal": same_identity,
        "score": score,
        "vetoes": vetoes,
        "common": sorted(left & right),
        "different": sorted(left ^ right),
        "attributes": fields,
        "spec_verdicts": spec_verdicts,
        "product_spec": master_spec.json(),
        "candidate_spec": candidate_spec.json(),
        "missing_identity": sorted(missing),
        "gtin": bool(
            not vetoes
            and item.external_gtin
            and item.external_gtin in gtins
            and not item.evidence.get("provisional")
        ),
        "complete": safe,
    }


def match_product(product, retailer, *, limit=15, threshold=92.0, margin=5.0):
    ranked = [
        (item, evaluate(product, item))
        for item in retrieve_candidates(product, retailer, limit=limit)
    ]
    from .decision_policy import default_preference

    ranked.sort(
        key=lambda pair: (
            not pair[1]["vetoes"],
            pair[1]["gtin"],
            pair[1]["complete"] and pair[1]["identity_equal"],
            default_preference(product.description, pair[0].name),
            pair[1]["score"],
        ),
        reverse=True,
    )
    eligible = [(item, result) for item, result in ranked if not result["vetoes"]]
    if not eligible:
        return "D" if ranked else "C", None, ranked
    item, best = eligible[0]

    def decision_score(pair):
        entry, result = pair
        return result["score"] + 10 * default_preference(product.description, entry.name)

    gap = decision_score(eligible[0]) - decision_score(eligible[1]) if len(eligible) > 1 else 100.0
    if best["gtin"] and sum(e["gtin"] for _, e in eligible) > 1:
        matches = [(entry, result) for entry, result in eligible if result["gtin"]]
        codes = {entry.external_gtin for entry, _ in matches}
        if len(codes) == 1 and all(result["complete"] for _, result in matches):
            chosen = min((entry for entry, _ in matches), key=lambda entry: entry.external_id)
            return "A", chosen, ranked
        return "C", None, ranked
    exact = [
        (entry, result)
        for entry, result in eligible
        if result["complete"] and result["identity_equal"]
    ]
    if len(exact) == 1 and exact[0][0].pk == item.pk:
        return "B", item, ranked
    if best["gtin"]:
        return "A", item, ranked
    if best["complete"] and best["score"] >= threshold and gap >= margin:
        return "B", item, ranked
    return "C", None, ranked
