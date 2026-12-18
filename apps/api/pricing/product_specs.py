import hashlib
import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from .normalization import fold_text, normalize_description, normalize_gtin, parse_measurements

DATA = Path(__file__).parent / "data"
COMPARATOR_VERSION = "atributos-2026-12-17.7"
NORMALIZER_VERSION = "erp-v2"


@lru_cache(maxsize=8)
def load_table(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def versions() -> dict[str, str]:
    return {
        "comparador": COMPARATOR_VERSION,
        "normalizador": NORMALIZER_VERSION,
        "equivalencias": hashlib.sha256((DATA / "equivalencias.yml").read_bytes()).hexdigest(),
        "prefixos": hashlib.sha256((DATA / "prefixos.yml").read_bytes()).hexdigest(),
    }


@dataclass(frozen=True)
class ProductSpec:
    brand: str
    family: str
    variant: tuple[str, ...]
    flavor: tuple[str, ...]
    package: tuple[str, ...]
    unit_measure: Decimal | None
    measure_unit: str
    quantity: int
    total_measure: Decimal | None
    sale_unit: str
    protected: tuple[str, ...]
    gtins: tuple[str, ...]
    origins: dict[str, str]

    def json(self) -> dict:
        return json.loads(json.dumps(asdict(self), default=str))


CandidateSpec = ProductSpec
FLAVORS = frozenset(
    "morango chocolate baunilha uva laranja limao maracuja coco abacaxi banana pessego".split()
)
PACKAGES = frozenset("pet vidro lata refil sache caixa pacote garrafa bandeja long_neck".split())
VARIANTS = frozenset(
    (
        "zero diet light integral desnatado semidesnatado lactose gas sem "
        "tradicional original adulto infantil 00"
    ).split()
)


def canonical_text(value: str) -> str:
    text = fold_text(value).lower()
    text = re.sub(r"\bcoca[\s-]*cola\b|\bcoca\b", "cocacola", text)
    text = re.sub(r"\bbeb[. /]+lact\b", "bebida lactea", text)
    text = re.sub(r"\bl\s*[.]?\s*neck\b", "long_neck", text)
    text = re.sub(r"\b(?:s\s*/\s*acucar|sem acucar|zero acucar|0 acucar)\b", "zero", text)
    text = re.sub(r"\bl(\d+)p(\d+)un\b", r"pack \1un leve \1 pague \2", text)
    groups = load_table("equivalencias.yml")["grupos"]
    for key in ("tradicional", "sache", "fatiado", "lata"):
        for form in groups[key]["formas"]:
            text = re.sub(r"\b" + re.escape(form) + r"\b", key, text)
    text = re.sub(r"(\d+)\s*(?:litros?|lts?)\b", r"\1 l", text)
    text = re.sub(r"(\d+)\s*(?:gramas|grs?)\b", r"\1 g", text)
    text = re.sub(r"(\d+)\s*(?:quilos?|kgs)\b", r"\1 kg", text)
    return normalize_description(text)


def specification(
    name: str, brand: str = "", gtins=(), evidence: dict | None = None
) -> ProductSpec:
    text = canonical_text(name)
    tokens = set(text.split())
    measure = parse_measurements(name)
    pack = int(measure["units_per_pack"])
    promo = re.search(r"\bl(\d+)p(\d+)un\b", fold_text(name).lower())
    if promo:
        pack = int(promo.group(1))
    amount = measure["amount"]
    sale = "kg" if re.search(r"(?:/\s*kg\b|\bkg\s*$|\bquilo\b)", name, re.I) else ""
    if evidence and evidence.get("sale_unit"):
        sale = str(evidence["sale_unit"])
    return ProductSpec(
        canonical_text(brand),
        next(iter(text.split()), ""),
        tuple(sorted(tokens & VARIANTS)),
        tuple(sorted(tokens & FLAVORS)),
        tuple(sorted(tokens & PACKAGES)),
        amount,
        str(measure["unit"]),
        pack,
        amount * pack if amount is not None else None,
        sale,
        tuple(sorted(tokens & (VARIANTS | FLAVORS))),
        tuple(g for g in gtins if normalize_gtin(g)),
        {"name": "regra", "brand": "detalhe" if evidence else "cadastro", "measure": "regra"},
    )


def compare_specs(left: ProductSpec, right: CandidateSpec) -> dict[str, str]:
    def compare(a, b):
        if a is None or b is None or a == "" or b == "" or a == () or b == ():
            return "desconhecido"
        return "igual" if a == b else "conflitante"

    result = {
        "marca": compare(left.brand, right.brand),
        "medida_unitaria": compare(
            (left.unit_measure, left.measure_unit) if left.unit_measure else None,
            (right.unit_measure, right.measure_unit) if right.unit_measure else None,
        ),
        "quantidade": compare(left.quantity, right.quantity),
        "medida_total": compare(left.total_measure, right.total_measure),
        "embalagem": compare(left.package, right.package),
        "sabor": compare(left.flavor, right.flavor),
        "variante": compare(left.variant, right.variant),
        "unidade_venda": compare(left.sale_unit, right.sale_unit),
    }
    if left.gtins and right.gtins:
        result["gtin"] = "igual" if set(left.gtins) & set(right.gtins) else "conflitante"
    return result


def identity_tokens(name: str) -> set[str]:
    from .normalization import MEASURE_TOKEN_RE, PACK_TOKEN_RE

    text = PACK_TOKEN_RE.sub(" ", MEASURE_TOKEN_RE.sub(" ", fold_text(name).lower()))
    return set(canonical_text(text).split()) - {"sache", "pacote", "caixa"}
