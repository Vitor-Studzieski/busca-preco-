import re
from decimal import Decimal

from .catalog_engine import normalize_name
from .models import Mapping, MasterProduct
from .normalization import fold_text, normalize_description, normalize_gtin

POPULAR = {
    "achocolatado": ("bebida láctea", "chocolate"),
    "biscoito": ("bolacha",),
    "bolacha": ("biscoito",),
    "refrigerante": ("refri",),
}
ACCENTS = {
    "cafe": "café",
    "acucar": "açúcar",
    "feijao": "feijão",
    "guarana": "guaraná",
    "maca": "maçã",
    "pao": "pão",
    "lactea": "láctea",
    "macarrao": "macarrão",
}


def sizes(amount: Decimal | None, unit: str) -> list[str]:
    if not amount or not unit:
        return []
    value = format(amount.normalize(), "f").replace(".", ",")
    result = [f"{value}{unit}", f"{value} {unit}"]
    if unit in {"ml", "g"} and amount >= 1000:
        value = format((amount / 1000).normalize(), "f").replace(".", ",")
        short = "l" if unit == "ml" else "kg"
        long = "litro" if unit == "ml" else "quilo"
        result.extend([f"{value}{short}", f"{value} {long}{'' if value == '1' else 's'}"])
    return result


def search_terms(product: MasterProduct, market: str = "") -> list[str]:
    confirmed = Mapping.objects.filter(product=product, status=Mapping.Status.CONFIRMED)
    names = list(confirmed.exclude(catalog_name="").values_list("catalog_name", flat=True))
    names.extend(a for a in product.aliases if isinstance(a, str))
    norm = normalize_name(product.description, product.brand)
    brands = {
        normalize_description(value)
        for value in confirmed.exclude(catalog_brand="").values_list("catalog_brand", flat=True)
    }
    brand = norm.brand or (brands.pop() if len(brands) == 1 else "")
    from .product_specs import load_table

    prefixes = load_table("prefixos.yml")["remover_na_consulta"].get(market, [])
    words = [
        w
        for w in norm.tokens
        if w not in prefixes
        and w not in brand.split()
        and w not in {"hortifruti", "pd", "kg", "un", "ml", "g", "l"}
        and not re.search(r"\d", w)
    ]
    noun = next((w for w in words if w not in norm.protected_tokens), "")
    variant = " ".join(w for w in words if w in norm.protected_tokens)
    terms = [g for g in product.eans.values_list("gtin14", flat=True) if normalize_gtin(g)]

    def add(*parts: str) -> None:
        phrase = " ".join(" ".join(parts).split())
        if len(phrase) < 3 or not any(c.isalpha() for c in phrase):
            return
        terms.extend(
            [phrase, fold_text(phrase), " ".join(ACCENTS.get(w, w) for w in phrase.split())]
        )

    for name in names:
        add(name)
    quantities = sizes(norm.measure_value, norm.measure_unit)
    if brand and noun:
        for q in quantities:
            add(brand, noun, q)
        add(brand, noun)
    if brand and variant:
        add(brand, variant)
    if noun:
        for q in quantities:
            add(noun, variant, q)
        add(noun, variant)
    add(" ".join(words[:3]))
    add(normalize_description(product.description))
    for synonym in POPULAR.get(noun, ()):
        add(brand, synonym)
    if brand:
        add(brand)
    return list(dict.fromkeys(terms))
