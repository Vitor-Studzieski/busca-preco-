"""Product matching exclusively for the live, single-product storefront search."""

import re
from decimal import Decimal

from .normalization import fold_text

MEASURE = re.compile(
    r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*"
    r"(litros?|litres?|quilogramas?|quilos?|kg|ml|mg|grs?|g|lts?|l)(?![a-z0-9])"
)
UNITS = {
    "l": ("volume", 1000),
    "lt": ("volume", 1000),
    "lts": ("volume", 1000),
    "litro": ("volume", 1000),
    "litros": ("volume", 1000),
    "litre": ("volume", 1000),
    "litres": ("volume", 1000),
    "ml": ("volume", 1),
    "kg": ("mass", 1000),
    "quilo": ("mass", 1000),
    "quilos": ("mass", 1000),
    "quilograma": ("mass", 1000),
    "quilogramas": ("mass", 1000),
    "g": ("mass", 1),
    "gr": ("mass", 1),
    "grs": ("mass", 1),
    "mg": ("mass", Decimal(".001")),
}
STOP = {"a", "as", "de", "da", "do", "das", "dos", "e", "em"}
PACKAGING = {"pet", "garrafa", "lata", "embalagem", "pacote", "caixa"}
VARIANTS = {
    "zero",
    "diet",
    "light",
    "cafeinada",
    "cafeinado",
    "cherry",
    "baunilha",
    "integral",
    "desnatado",
    "semidesnatado",
    "condensado",
    "evaporado",
    "vegetal",
    "lactose",
    "acucar",
    "organico",
    "instantaneo",
    "soluvel",
    "retornavel",
    "refil",
    "concentrado",
    "pronto",
    "aromatizado",
}
# A storefront may prepend a category to a brand. Only allow known associations.
BRAND_CATEGORIES = {
    "coca cola": {"refrigerante"},
    "coca": {"refrigerante"},
    "fanta": {"refrigerante"},
    "sprite": {"refrigerante"},
    "pepsi": {"refrigerante"},
    "guarana antarctica": {"refrigerante"},
}
BUNDLE = re.compile(r"\+|\bleve\b|\bpague\b|\b\d+\s*[x×]\s*\d|\bkit\b|\bfardo\b|\bcombo\b")
WORD = re.compile(r"[a-z0-9]+")
ACCESSORIES = {
    "copo",
    "caneca",
    "camiseta",
    "camisa",
    "brinquedo",
    "adesivo",
    "chaveiro",
    "vela",
    "sabonete",
    "shampoo",
    "essencia",
}
ALIASES = {"antartica": "antarctica", "antartico": "antarctico", "refrigerantes": "refrigerante"}


def without_size(term):
    return " ".join(MEASURE.sub(" ", fold_text(term).lower()).split()) or term


def search_terms(term):
    """Storefront query variations for unit search only."""
    original = " ".join(term.split())
    folded = fold_text(original).lower()
    canonical = " ".join(ALIASES.get(word, word) for word in folded.split())
    alternate = re.sub(r"\bantarctica\b", "antartica", canonical)
    compact = re.sub(
        r"\b(\d+(?:[.,]\d+)?)\s*(litros?|quilogramas?|quilos?)\b",
        lambda m: m[1] + ("l" if m[2].startswith("litro") else "kg"),
        canonical,
    )
    broad = " ".join(MEASURE.sub(" ", compact).split())
    return list(
        dict.fromkeys(
            value for value in (compact, original, canonical, folded, alternate, broad) if value
        )
    )


def _parts(value):
    value = fold_text(value).lower()
    measures = set()
    for match in MEASURE.finditer(value):
        unit, factor = UNITS[match[2]]
        measures.add((unit, Decimal(match[1].replace(",", ".")) * factor))
    value = MEASURE.sub(" ", value)
    value = re.sub(r"\bsem\s+acucar\b", "zero", value)
    value = re.sub(r"\bsem\s+lactose\b", "zero lactose", value)
    value = re.sub(r"\b(?:refrigerantes)\b", "refrigerante", value)
    return {ALIASES.get(word, word) for word in WORD.findall(value)} - STOP, measures


def matching_candidates(term, candidates):
    """Return only candidates consistent with the requested identity and size."""
    query = fold_text(term).lower().strip()
    words, measures = _parts(query)
    matches = []
    for candidate in candidates:
        if query.isdigit() and len(query) >= 8:
            if query in (candidate.external_gtin, candidate.external_sku, candidate.external_id):
                matches.append((candidate.observed_price is None, 0, candidate))
            continue
        if not words and not measures:
            continue
        name = fold_text(candidate.name).lower()
        if BUNDLE.search(name) and not BUNDLE.search(query):
            continue
        name_words, name_measures = _parts(candidate.name)
        brand_words, _ = _parts(candidate.brand)
        measure_words, declared_measures = _parts(candidate.measure)
        # Retail APIs often use "un" solely as the selling unit.
        measure_words -= {"un", "unidade", "unidades", "unid"}
        available_words = name_words | brand_words | measure_words
        available_measures = name_measures | declared_measures
        if not words.issubset(available_words) or not measures.issubset(available_measures):
            continue
        # A name-only search discovers variants and package sizes. Keep the full
        # titles so the user can distinguish flavors and formats in the results.
        if not measures:
            if (name_words & ACCESSORIES) - words:
                continue
            matches.append(
                (candidate.observed_price is None, len(available_words - words), candidate)
            )
            continue
        # Conflicting sizes in the same title often indicate multipacks or another item.
        if measures and available_measures != measures:
            continue
        allowed = set(PACKAGING)
        for brand, categories in BRAND_CATEGORIES.items():
            brand_words_query = set(brand.split())
            if brand_words_query.issubset(words):
                allowed.update(categories)
        # Original is the unflavoured default, but never substitute an explicit variant.
        allowed.add("original")
        extra = available_words - words
        # A declared brand may be omitted in a generic search, provided it adds no variant.
        extra -= brand_words - VARIANTS
        if extra - allowed:
            continue
        if (available_words & VARIANTS) - (words & VARIANTS):
            continue
        matches.append((candidate.observed_price is None, len(extra), candidate))
    return [candidate for _, _, candidate in sorted(matches, key=lambda item: item[:2])]
