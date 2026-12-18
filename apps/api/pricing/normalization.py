import json
import re
import unicodedata
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

ABBREVIATIONS = {
    "achoc": "achocolatado",
    "bdj": "bandeja",
    "bisc": "biscoito",
    "chicle": "chiclete",
    "choc": "chocolate",
    "cerv": "cerveja",
    "conc": "concentrado",
    "cx": "caixa",
    "cr": "creme",
    "detg": "detergente",
    "desn": "desnatado",
    "ext": "extrato",
    "ferm": "fermentado",
    "emp": "emporio",
    "fgo": "frango",
    "flv": "hortifruti",
    "gfa": "garrafa",
    "grf": "garrafa",
    "fat": "fatiado",
    "hig": "higienico",
    "integ": "integral",
    "inst": "instantaneo",
    "int": "integral",
    "lact": "lactose",
    "lta": "lata",
    "lt": "lata",
    "lv": "longa vida",
    "min": "mineral",
    "pt": "pote",
    "pct": "pacote",
    "qjo": "queijo",
    "refri": "refrigerante",
    "refrig": "refrigerante",
    "sc": "sache",
    "sachet": "sache",
    "tom": "tomate",
    "trad": "tradicional",
    "tradic": "tradicional",
    "uht": "longa vida",
    "vd": "vidro",
}
ABBREVIATIONS.update(
    {
        key: entry["expansion"]
        for key, entry in json.loads(
            Path(__file__).with_name("erp_abbreviations.v1.json").read_text(encoding="utf-8")
        ).items()
    }
)
STOPWORDS = frozenset({"a", "as", "com", "da", "das", "de", "do", "dos", "e", "em", "para", "por"})
TOKEN_RE = re.compile(r"[a-z0-9]+")
MEASURE_RE = re.compile(r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*(kg|grs?|g|ml|m|l|un)(?![a-z])", re.I)
PACK_RE = re.compile(
    r"\b(?:(?:cx|c|fd|fardo|multipack)\s*[/ ]*|com\s*)(\d+)\s*(?:un|unidades?)?\b|"
    r"\b(\d+)\s*(?:dz|duzia|duzias)\b",
    re.I,
)
MULTIPACK_RE = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(kg|grs?|g|ml|l)\b", re.I)
MEASURE_TOKEN_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:kg|grs?|g|ml|m|l|un)\b", re.I)
PACK_TOKEN_RE = re.compile(
    r"\b(?:(?:(?:cx|c|fd|fardo|multipack)\s*[/ ]*|com\s*)\d+\s*(?:un|unidades?)?|"
    r"\d+\s*(?:dz|duzia|duzias))\b",
    re.I,
)
UNIT_COUNT_RE = re.compile(r"(?<![a-z0-9])(\d+)\s*(?:un|unid|unidades?)(?![a-z])", re.I)
SEARCH_UNIT_RE = re.compile(
    r"(?<![a-z0-9])(?:kg|quilo|quilos|quilograma|quilogramas|kilo|kilos|grs?|g|ml|m|l|un)(?![a-z])",
    re.I,
)
DIMENSION_RE = re.compile(
    r"(?<!\d)(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)(?:\s*cm)?\b",
    re.I,
)
PACKAGE_FORMAT_TOKENS = frozenset({"pet", "vidro", "lata", "sache", "sachet"})


def fold_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    return "".join(character for character in normalized if not unicodedata.combining(character))


@lru_cache(maxsize=32768)
def normalize_description(value: str) -> str:
    text = catalog_measure_text(value).lower().replace("º", " ")
    text = re.sub(r"\bbeb[. /]+lact\b", "bebida lactea", text)
    text = re.sub(r"\bsem\s+lac\b", "sem lactose", text)
    for source, replacement in ABBREVIATIONS.items():
        text = re.sub(rf"\b{re.escape(source)}\b", replacement, text)
    tokens = TOKEN_RE.findall(text)
    return " ".join(token for token in tokens if token not in STOPWORDS)


def catalog_measure_text(value: str) -> str:
    """Separate weights attached to catalog abbreviations, e.g. RET1L."""
    text = re.sub(
        r"\b([a-z]{2,})(\d+(?:[.,]\d+)?(?:kg|grs?|g|ml|l|m|un))\b",
        r"\1 \2",
        fold_text(value),
        flags=re.I,
    )
    units = {
        "lt": "l",
        "lts": "l",
        "litro": "l",
        "litros": "l",
        "kg": "kg",
        "kgs": "kg",
        "quilograma": "kg",
        "quilogramas": "kg",
        "gr": "g",
        "grs": "g",
        "grama": "g",
        "gramas": "g",
        "und": "un",
        "unid": "un",
        "unidade": "un",
        "unidades": "un",
    }
    pattern = (
        r"(?<!\d)(\d+(?:[.,]\d+)?)\s*("
        + "|".join(sorted(units, key=len, reverse=True))
        + r")(?![a-z])"
    )
    return re.sub(pattern, lambda match: f"{match[1]}{units[match[2].lower()]}", text, flags=re.I)


def canonical_measure(value: Decimal, unit: str) -> tuple[Decimal, str]:
    normalized_unit = unit.lower()
    if normalized_unit in {"gr", "grs"}:
        normalized_unit = "g"
    if normalized_unit == "kg":
        return value * Decimal("1000"), "g"
    if normalized_unit == "l":
        return value * Decimal("1000"), "ml"
    return value, normalized_unit


def parse_measurements(value: str) -> dict[str, object]:
    text = catalog_measure_text(value).lower()
    pack = PACK_RE.search(text)
    multipack = MULTIPACK_RE.search(text)
    pack_count = None
    if pack:
        if pack.group(1):
            pack_count = int(pack.group(1))
        elif pack.group(2):
            pack_count = int(pack.group(2)) * 12
    if multipack:
        count = int(multipack.group(1))
        amount = Decimal(multipack.group(2).replace(",", "."))
        amount, unit = canonical_measure(amount, multipack.group(3))
        return {"amount": amount, "unit": unit, "units_per_pack": count}
    matches = [
        match
        for match in MEASURE_RE.finditer(text)
        if not re.search(r"(?:\bc[ /]+|com\s*)$", text[max(0, match.start() - 8) : match.start()])
    ]
    unit_count = UNIT_COUNT_RE.search(text)
    # A standalone 8UN describes eight units in the package, once. Only
    # multiply a separate unit count when a weight or volume also appears.
    has_weight_or_volume = any(match.group(2).lower() != "un" for match in matches)
    units_per_pack = pack_count or (
        int(unit_count.group(1)) if unit_count and has_weight_or_volume else 1
    )
    if not matches:
        count = pack_count
        if count is None:
            count = int(unit_count.group(1)) if unit_count else None
        if count is not None:
            return {"amount": Decimal(count), "unit": "un", "units_per_pack": 1}
        return {"amount": None, "unit": "", "units_per_pack": 1}
    match = matches[-1]
    amount = Decimal(match.group(1).replace(",", "."))
    unit = match.group(2).lower()
    amount, unit = canonical_measure(amount, unit)
    return {
        "amount": amount,
        "unit": unit,
        "units_per_pack": units_per_pack,
    }


def _raw_measurement(value: str) -> tuple[str, str] | None:
    text = catalog_measure_text(value).lower()
    multipack = MULTIPACK_RE.search(text)
    if multipack:
        return multipack.group(2), multipack.group(3).lower()
    matches = [
        match
        for match in MEASURE_RE.finditer(text)
        if not re.search(r"(?:\bc[ /]+|com\s*)$", text[max(0, match.start() - 8) : match.start()])
    ]
    if not matches:
        return None
    match = matches[-1]
    return match.group(1), match.group(2).lower()


def _candidate_measurement(candidate_name: str, candidate_measure: str) -> dict[str, object]:
    """Prefer stated net weight over a separate unit-count label.

    Some retailer pages expose a title such as ``450G`` and a separate
    quantity description such as ``6un``. The count describes the sale format,
    not a conflicting net weight. Explicit packs in the title (``C/6``,
    ``6 x 75G``, etc.) still keep their pack count.
    """
    name_measure = parse_measurements(candidate_name)
    field_measure = parse_measurements(candidate_measure)
    normalized_name = fold_text(candidate_name).lower()
    if (
        name_measure["amount"] is not None
        and name_measure["unit"] in {"g", "ml"}
        and field_measure["amount"] is not None
        and field_measure["unit"] == "un"
        and not PACK_RE.search(normalized_name)
        and not MULTIPACK_RE.search(normalized_name)
    ):
        return name_measure
    candidate_text = " ".join(value for value in (candidate_name, candidate_measure) if value)
    return parse_measurements(candidate_text)


def _name_tokens_without_measure(value: str) -> tuple[str, ...]:
    text = MULTIPACK_RE.sub(" ", value or "")
    text = PACK_TOKEN_RE.sub(" ", text)
    text = UNIT_COUNT_RE.sub(" ", text)
    text = MEASURE_TOKEN_RE.sub(" ", text)
    text = PACK_TOKEN_RE.sub(" ", text)
    return tuple(sorted(normalize_description(text).split()))


def count_only_pack_compatible(
    master_text: str,
    candidate_name: str,
    candidate_measure: str = "",
) -> bool:
    """Allow a catalog net weight when the list gives only the same pack count.

    For example, ``Yakult C/6UN`` can match ``Yakult C/6UN 480G``. This is
    limited to an explicit multi-unit count in both names and identical product
    wording after size and pack tokens are removed.
    """
    master = parse_measurements(master_text)
    candidate = _candidate_measurement(candidate_name, candidate_measure)
    if (
        master["amount"] is None
        or master["unit"] != "un"
        or candidate["amount"] is None
        or candidate["unit"] not in {"g", "ml"}
    ):
        return False
    try:
        master_count = int(master["amount"])
        candidate_count = int(candidate["units_per_pack"])
    except (TypeError, ValueError, OverflowError):
        return False
    if (
        master_count <= 1
        or Decimal(master_count) != master["amount"]
        or master_count != candidate_count
    ):
        return False
    candidate_explicit_pack = (
        PACK_RE.search(fold_text(candidate_name).lower())
        or MULTIPACK_RE.search(fold_text(candidate_name).lower())
        or UNIT_COUNT_RE.search(fold_text(candidate_name).lower())
    )
    return bool(
        candidate_explicit_pack
        and _name_tokens_without_measure(master_text)
        == _name_tokens_without_measure(candidate_name)
    )


def measurement_compatible(
    master_text: str,
    candidate_name: str,
    candidate_measure: str = "",
) -> bool:
    """Match parsed amounts, or an omitted decimal separator on the same exact name."""
    master = parse_measurements(master_text)
    candidate = _candidate_measurement(candidate_name, candidate_measure)
    if count_only_pack_compatible(master_text, candidate_name, candidate_measure):
        return True
    candidate_text = " ".join(value for value in (candidate_name, candidate_measure) if value)
    if (
        master["amount"] is None
        or candidate["amount"] is None
        or master["unit"] != candidate["unit"]
        or master["units_per_pack"] != candidate["units_per_pack"]
    ):
        return False
    if master["amount"] == candidate["amount"]:
        return True

    master_raw = _raw_measurement(master_text)
    candidate_raw = _raw_measurement(candidate_text)
    if not master_raw or not candidate_raw:
        return False
    master_amount, master_unit = master_raw
    candidate_amount, candidate_unit = candidate_raw
    if master_unit != candidate_unit:
        return False
    master_has_separator = "," in master_amount or "." in master_amount
    candidate_has_separator = "," in candidate_amount or "." in candidate_amount
    if master_has_separator == candidate_has_separator:
        return False
    if re.sub(r"\D", "", master_amount) != re.sub(r"\D", "", candidate_amount):
        return False
    return _name_tokens_without_measure(master_text) == _name_tokens_without_measure(candidate_name)


def normalize_gtin(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) not in {8, 12, 13, 14}:
        return ""
    body = digits[:-1]
    weighted = sum(
        int(digit) * (3 if position % 2 == 0 else 1)
        for position, digit in enumerate(reversed(body))
    )
    check_digit = (10 - weighted % 10) % 10
    if check_digit != int(digits[-1]):
        return ""
    return digits.zfill(14)


def generate_search_terms(description: str, eans: list[str] | None = None) -> list[str]:
    terms = []
    for ean in eans or []:
        normalized_ean = normalize_gtin(ean)
        if normalized_ean:
            terms.append(normalized_ean)
    original = " ".join(fold_text(description).split())
    normalized = normalize_description(description)
    broad = PACK_TOKEN_RE.sub(" ", MEASURE_TOKEN_RE.sub(" ", normalized))
    broad = SEARCH_UNIT_RE.sub(" ", broad)
    broad = " ".join(broad.split())
    core_tokens = [
        token for token in TOKEN_RE.findall(broad) if token not in SEARCH_DEPARTMENT_NOISE
    ]
    core = " ".join(core_tokens)
    for query in (original, core, normalized, broad):
        if (
            query
            and len(query) >= 3
            and query.casefold() not in {item.casefold() for item in terms}
        ):
            terms.append(query)
    return terms[:5]


SEARCH_DEPARTMENT_NOISE = frozenset(
    {
        "achocolatado",
        "hortifruti",
        "padaria",
        "rotisserie",
        "rot",
        "departamento",
        "flv",
        "pd",
        "pacote",
        "pack",
        "embalagem",
    }
)


def equivalent_brand(master: str, candidate: str, description: str, name: str) -> bool:
    left, right = normalize_description(master), normalize_description(candidate)
    if not left or not right:
        return False
    if left == right:
        return True
    a, b = left.replace(" ", ""), right.replace(" ", "")
    title = normalize_description(name)
    erp = normalize_description(description)
    if a == b and a in {"cocacola", "hellmanns"}:
        return True
    if (left, right) in {("garoto", "baton"), ("nestle", "prestigio"), ("conti", "taubaiana")}:
        return {left, right} <= set(title.split()) & set(erp.split())
    if left == "antarctica" and right == "guarana antarctica":
        return (
            "guarana" in erp.split()
            and bool({"ant", "antarctica"} & set(erp.split()))
            and "antarctica" in title.split()
            and bool({"guarana", "guar"} & set(title.split()))
        )
    prefix, _, remainder = right.partition(" ")
    if right in {"fortaleza vinagre", "fanta laranja"} and prefix == left:
        return set(right.split()) <= set(title.split()) & set(erp.split())
    if left == "emporio sao joao" and right == "sao joao":
        return left in title and left in erp
    if prefix in {"agua", "cerveja", "guarana", "refrigerante"} and remainder == left:
        return set(right.split()) <= set(title.split()) and left in erp.split()
    if a == "cocacola" and b == "cocacolasemacucar":
        return (
            "cocacola" in title.replace(" ", "")
            and ("coca" in erp.split() or "cocacola" in erp.split())
            and all("zero" in label.split() or "sem acucar" in label for label in (title, erp))
        )
    return False


def hard_match_veto(master: dict[str, object], candidate: dict[str, object]) -> list[str]:
    vetoes: list[str] = []
    master_brand = normalize_description(str(master.get("brand") or ""))
    candidate_brand = normalize_description(str(candidate.get("brand") or ""))
    if (
        master_brand
        and candidate_brand
        and not equivalent_brand(
            master_brand,
            candidate_brand,
            str(master.get("description") or ""),
            str(candidate.get("name") or ""),
        )
    ):
        vetoes.append("marca diferente")
    master_measure = parse_measurements(str(master.get("description") or ""))
    candidate_measure = _candidate_measurement(
        str(candidate.get("name") or ""), str(candidate.get("measure") or "")
    )
    if (
        master_measure["amount"] is not None
        and candidate_measure["amount"] is not None
        and not measurement_compatible(
            str(master.get("description") or ""),
            str(candidate.get("name") or ""),
            str(candidate.get("measure") or ""),
        )
    ):
        vetoes.append("medida diferente")
    if (
        master_measure["amount"] is not None
        and candidate_measure["amount"] is not None
        and master_measure["units_per_pack"] != candidate_measure["units_per_pack"]
        and not count_only_pack_compatible(
            str(master.get("description") or ""),
            str(candidate.get("name") or ""),
            str(candidate.get("measure") or ""),
        )
    ):
        vetoes.append("quantidade por embalagem diferente")

    master_dimensions = _dimension_signature(str(master.get("description") or ""))
    candidate_dimensions = _dimension_signature(
        " ".join(
            value
            for value in (str(candidate.get("name") or ""), str(candidate.get("measure") or ""))
            if value
        )
    )
    if master_dimensions and candidate_dimensions and master_dimensions != candidate_dimensions:
        vetoes.append("dimensões diferentes")

    master_tokens = set(normalize_description(str(master.get("description") or "")).split())
    candidate_tokens = set(
        normalize_description(
            " ".join(
                value
                for value in (str(candidate.get("name") or ""), str(candidate.get("measure") or ""))
                if value
            )
        ).split()
    )
    master_packages = master_tokens & PACKAGE_FORMAT_TOKENS
    candidate_packages = candidate_tokens & PACKAGE_FORMAT_TOKENS
    if master_packages and candidate_packages and not master_packages & candidate_packages:
        vetoes.append("embalagem diferente")
    return vetoes


def _dimension_signature(value: str) -> tuple[Decimal, Decimal] | None:
    match = DIMENSION_RE.search(fold_text(value).lower())
    if not match:
        return None
    dimensions = tuple(sorted(Decimal(part.replace(",", ".")) for part in match.groups()))
    return dimensions
