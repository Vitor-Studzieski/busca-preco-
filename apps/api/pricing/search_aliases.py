import re

from .auto_mapping import _identified_brands, _name_match_text


def compact_catalog_query(description):
    name = _name_match_text(description)
    name = re.sub(r"^(?:beb|bebida)\s+mist[ao]\s+", "", name)
    name = re.sub(r"^(?:biscoito|refrigerante|salgadinho)\s+", "", name)
    return name if len(name.split()) >= 2 else ""


def catalog_search_terms(description):
    """Search short phrases, retaining the full description for ranking."""
    name = _name_match_text(description)
    words = [
        word
        for word in name.split()
        if word
        not in {
            "un",
            "kg",
            "garrafa",
            "sache",
            "pacote",
            "caixa",
            "hortifruti",
        }
    ]
    brands = sorted(_identified_brands(description), key=len, reverse=True)
    terms = []
    for brand in brands:
        remaining = re.sub(rf"\b{re.escape(brand)}\b", " ", " ".join(words)).split()
        if remaining:
            if len(remaining) >= 2:
                terms.append(" ".join([*remaining[:2], brand, *remaining[2:3]]))
            terms.extend([f"{remaining[0]} {brand}", f"{brand} {remaining[0]}"])
            if len(remaining) > 1:
                terms.append(f"{brand} {' '.join(remaining[:2])}")
    if len(words) >= 2:
        terms.extend([" ".join(words), " ".join(words[-2:]), " ".join(words[:2])])
    if len(words) >= 3:
        terms.append(" ".join(words[1:]))
    if "cocacola" in words:
        terms.insert(0, " ".join(words).replace("cocacola", "coca cola"))
        terms.append("coca cola retornavel")
    return list(dict.fromkeys(term for term in terms if len(term) >= 3))


def confianca_search_terms(description):
    name = _name_match_text(description)
    brands = sorted(_identified_brands(description), key=len, reverse=True)
    terms = catalog_search_terms(description)
    preferred = []
    if {"kapo", "uva"} <= set(name.split()):
        preferred.extend(["suco kapo uva", "del valle kapo uva"])
    for brand in brands:
        words = re.sub(rf"\b{re.escape(brand)}\b", " ", name).split()
        words = [
            word
            for word in words
            if word not in {"un", "kg", "tipo", "congelado", "congelada"}
            and not re.search(r"\d", word)
        ]
        if words:
            preferred.append(f"{words[0]} {brand}")
            if len(words) > 1:
                preferred.append(f"{words[0]} {words[1]} {brand}")
    meat = re.search(
        r"\b(?:acem|alcatra|picanha|fraldinha|musculo|patinho|paleta|maminha|costela|coxao)\b",
        name,
    )
    if meat and not brands:
        preferred.extend([f"carne {meat.group()}", f"{meat.group()} bovino"])
    return list(dict.fromkeys([*preferred, *terms]))[:7]


pompeia_search_terms = catalog_search_terms


def catalog_search_aliases(description):
    if not description.upper().startswith("FLV "):
        return []
    name = _name_match_text(description)
    aliases = []
    for source, replacements in {
        "ponkan": ("poncan",),
        "moricote": ("murcote", "morgote"),
        "mexerica": ("mexirica",),
        "gala": ("galla",),
    }.items():
        if re.search(rf"\b{source}\b", name):
            aliases.extend(re.sub(rf"\b{source}\b", value, name) for value in replacements)
    return aliases
