from .normalization import generate_search_terms


def product_search_queries(product, eans=()):
    """Keep the full description, brand and sale quantity in the first searches."""
    description = " ".join(product.description.split())
    brand = (product.brand or "").strip()
    amount = product.measure_amount
    unit = (product.measure_unit or "").strip()
    quantity = ""
    if amount is not None and unit:
        formatted = format(amount, "f")
        if "." in formatted:
            formatted = formatted.rstrip("0").rstrip(".")
        quantity = f"{formatted}{unit}"
    full = " ".join(
        filter(
            None,
            [
                description,
                brand if brand.casefold() not in description.casefold() else "",
                quantity if quantity.casefold() not in description.casefold() else "",
            ],
        )
    )
    terms = [
        full,
        description,
        " ".join(filter(None, [brand, quantity])),
        " ".join(filter(None, [description, brand])),
        *eans,
        *generate_search_terms(description),
    ]
    seen = set()
    result = []
    for term in terms:
        term = " ".join(term.split())
        if len(term) >= 3 and term.casefold() not in seen:
            seen.add(term.casefold())
            result.append(term)
    return result
