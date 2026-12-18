import re
import time
from datetime import timedelta
from decimal import Decimal
from functools import lru_cache

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rapidfuzz.fuzz import token_sort_ratio

from .audit import record_audit
from .models import CollectionJob, Mapping, MappingCandidate, ProductEAN
from .normalization import (
    MEASURE_TOKEN_RE,
    PACK_TOKEN_RE,
    catalog_measure_text,
    count_only_pack_compatible,
    hard_match_veto,
    measurement_compatible,
    normalize_description,
    normalize_gtin,
    parse_measurements,
)

AUTO_MATCH_CANDIDATE_MAX_AGE = timedelta(days=30)
CATALOG_NAME_NOISE = frozenset(
    {
        "bandeja",
        "cortes",
        "embalagem",
        "flv",
        "granel",
        "hortifruti",
        "liquido",
        "pd",
        "pack",
        "pacote",
    }
)
IDENTITY_DESCRIPTOR_TOKENS = frozenset(
    {
        "achocolatado",
        "agua",
        "arroz",
        "azeite",
        "beb",
        "bebida",
        "biscoito",
        "bolacha",
        "cafe",
        "caixa",
        "copo",
        "embalagem",
        "fatiado",
        "garrafa",
        "gd",
        "grande",
        "lactea",
        "lager",
        "leite",
        "lata",
        "macarrao",
        "margarina",
        "mista",
        "miolo",
        "mineral",
        "oliva",
        "pacote",
        "pao",
        "pet",
        "portugal",
        "queijo",
        "refrigerante",
        "sache",
        "sachet",
        "vidro",
        "suco",
        "del",
        "valle",
        "nectar",
        "refresco",
        "retornavel",
        "sleek",
        "tradicional",
        "vacuo",
        "verde",
        "congelado",
        "congelada",
        "multipack",
        "bov",
        "boi",
        "bovina",
        "carne",
        "kg",
        "g",
        "ml",
        "l",
        "un",
        "unidade",
        "unidades",
    }
)
PROTECTED_IDENTITY_TOKENS = frozenset(
    (
        "zero sem com light diet integral desnatado semi lactose acucar sal doce normal "
        "premium refil plus gas levinho organico uva morango laranja limao maracuja maca "
        "fuji argentina pink lady gala galla red delicious granny smith abacaxi coco "
        "chocolate baunilha cracker tortinha maizena passatempo bono negresco oreo bisteca "
        "tradicional apimentado cebola salsa alho manteiga frango bovina suina suino peixe "
        "atum sardinha milho ervilha calabresa bacon presunto queijo requeijao creme "
        "churrasco picanha costela coxao duro mole patinho alcatra fraldinha musculo "
        "lagarto acem paleta peito maminha cupim file contra janela minga traseiro "
        "dianteiro moida moido original intense ultra lager malzbier duplo malte grande "
        "branco primavera maciez white roxa roxo pera lima baiana cereja asa assado espeto "
        "forma leite folha dupla tripla guarana tubaina linguica toscana pimenta "
        "pasteurizado cryson autumn crisp curada salsicha salame azedo verde vermelho "
        "amarelo preto retornavel paio apresuntado mussarela minas parmesao prato coalho "
        "cheddar gorgonzola ricota provolone cerveja agua tonica ketchup salgada banana "
        "brocolis amendoim filezinho empanado papaya formosa palha laranjoca grape caju "
        "loucas roupa thompson vitoria pao temperado temperada congelado congelada fresco "
        "fresca resfriado resfriada manjericao"
    ).split()
)
IDENTITY_VARIANT_GROUPS = (
    frozenset({"zero", "normal", "light", "diet"}),
    frozenset({"integral", "desnatado", "semi"}),
    frozenset({"bovina", "suino", "frango", "peixe"}),
    frozenset({"hortifruti", "pao"}),
    frozenset(
        {
            "mussarela",
            "minas",
            "parmesao",
            "prato",
            "coalho",
            "cheddar",
            "gorgonzola",
            "ricota",
            "provolone",
        }
    ),
    frozenset(
        {
            "salsicha",
            "salame",
            "linguica",
            "calabresa",
            "paio",
            "bacon",
            "presunto",
            "apresuntado",
        }
    ),
    frozenset(
        {
            "bisteca",
            "costela",
            "coxao",
            "alcatra",
            "picanha",
            "fraldinha",
            "musculo",
            "lagarto",
            "acem",
            "paleta",
            "peito",
            "maminha",
            "cupim",
            "file",
            "contra",
            "patinho",
            "mocoto",
        }
    ),
    frozenset({"pera", "lima", "baiana"}),
    frozenset({"fuji", "gala", "galla", "granny", "pink", "red"}),
    frozenset({"ponkan", "moricote", "satsuma", "clementina"}),
    frozenset({"uva", "morango", "laranja", "limao", "maracuja", "maca", "abacaxi", "coco"}),
    frozenset({"chocolate", "baunilha", "morango", "uva", "laranja", "limao"}),
    frozenset({"salgada", "temperada", "curada", "apimentado", "azedo"}),
    frozenset({"fresco", "fresca", "resfriado", "resfriada", "congelado", "congelada"}),
    frozenset({"thompson", "vitoria", "crimson", "autumn", "crisp", "gala", "fuji", "granny"}),
    frozenset({"original", "intense", "ultra", "lager", "malzbier", "duplo", "malte"}),
    frozenset({"white", "branco", "preto", "roxo", "roxa", "verde", "amarelo", "vermelho"}),
)
IDENTITY_VARIANT_TOKENS = frozenset().union(*IDENTITY_VARIANT_GROUPS)
SHARED_NAME_NOISE_TOKENS = frozenset(
    {
        "kg",
        "g",
        "ml",
        "m",
        "l",
        "un",
        "unidade",
        "unidades",
        "lata",
        "pet",
        "vidro",
        "sache",
        "sachet",
        "garrafa",
        "caixa",
        "pacote",
        "pack",
        "fatiado",
        "fatiada",
    }
)
OPTIONAL_CATALOG_DETAIL_TOKENS = frozenset(
    {
        "bovina",
        "resfriado",
        "resfriada",
        "fresco",
        "fresca",
        "tradicional",
        "verde",
        "roxa",
        "roxo",
        "lager",
        "sleek",
        "retornavel",
        "malte",
    }
)
OPTIONAL_CATALOG_OMISSION_TOKENS = frozenset(
    {"bovina", "pera", "lima", "baiana", "roxa", "roxo", "tradicional"}
)
SEMANTIC_GENERIC_TOKENS = frozenset(
    (
        "acucar agua arroz batata bacon bebida biscoito bombom cafe carne carvao cerveja "
        "chocolate cristal creme doce farinha feijao iogurte leite macarrao maionese molho "
        "oleo queijo refrigerante refresco salgadinho suco sorvete tipo sanitaria palito "
        "palha fina fino extra forte cracker tortinha bauru torta brocolis amendoim maizena "
        "fatiado file contra vacuo congelado integral torrado trigo carioca refinado papel "
        "toalha ovos caseiro grill tonica polpa kids puro malte mussarela presunto salsicha "
        "salame guarana tubaina requeijao cremoso ralado folha dupla tripla guardanapo "
        "higienico linguica pao"
    ).split()
)
SEMANTIC_NON_ANCHOR_TOKENS = frozenset(
    (
        "zero sem com light diet integral desnatado semi lactose acucar sal doce normal "
        "premium refil plus gas levinho organico uva morango laranja limao maracuja maca "
        "fuji argentina pink lady gala galla red delicious granny smith abacaxi coco "
        "chocolate baunilha banana salgada torta bauru brocolis amendoim pao caseiro casa "
        "japones filezinho empanado papaya formosa palha laranjoca grape caju loucas roupa "
        "semente thompson vitoria carvao tradicional apimentado cebola salsa alho manteiga "
        "frango bovina suina suino peixe atum sardinha milho ervilha calabresa bacon "
        "presunto queijo requeijao creme churrasco white roxa roxo pera lima baiana cereja "
        "asa assado espeto forma leite malzbier ultra duplo malte puro malte primavera "
        "maciez familia famiglia guarana tubaina toscana pimenta pasteurizado cryson autumn "
        "crisp curada salsicha salame azedo verde vermelho amarelo preto pet vidro garrafa "
        "retornavel lata sache"
    ).split()
)
SEMANTIC_CATEGORY_FALLBACK_TOKENS = frozenset({"mussarela"})
AUTO_MATCH_ABBREVIATIONS = {
    "calab": "calabresa",
    "guar": "guarana",
    "sui": "suino",
    "chac": "chacara",
    "conc": "concentrado",
    "cond": "condensado",
    "crem": "cremoso",
    "fat": "fatiado",
    "fgo": "frango",
    "ferm": "fermentado",
    "fand": "fandangos",
    "guard": "guardanapo",
    "hig": "higienico",
    "almof": "almofada",
    "inst": "instantaneo",
    "int": "integral",
    "iog": "iogurte",
    "lact": "lactose",
    "liq": "liquido",
    "ling": "linguica",
    "mac": "macarrao",
    "marg": "margarina",
    "mist": "mistura",
    "paraf": "parafuso",
    "perf": "perfumado",
    "perdig": "perdigao",
    "qjo": "queijo",
    "req": "requeijao",
    "ref": "refinado",
    "refrig": "refrigerante",
    "salg": "salgadinho",
    "salsar": "salsaretti",
    "sard": "sardinha",
    "sdo": "semolado",
    "sta": "santa",
    "sobrec": "sobrecoxa",
    "espag": "espaguete",
    "trad": "tradicional",
    "tradic": "tradicional",
    "vde": "verde",
    "ret": "retornavel",
    "nat": "natural",
    "oliv": "oliva",
    "passat": "passatempo",
    "antarct": "antarctica",
    "vd": "vidro",
    "chicken": "frango",
}
MEAT_CUT_IDENTITY_TOKENS = frozenset(
    {
        "acem",
        "alcatra",
        "bisteca",
        "costela",
        "costelao",
        "coxao",
        "cupim",
        "contra",
        "file",
        "fraldinha",
        "lagarto",
        "maminha",
        "mocoto",
        "musculo",
        "paleta",
        "patinho",
        "peito",
        "picanha",
    }
)
SALE_UNIT_RE = re.compile(
    r"(?<![a-z0-9])(kg|quilo|quilos|quilograma|quilogramas|kilo|kilos|un|unid|unidade|unidades|mc|ma[cç]os?)(?![a-z])",
    re.I,
)
CATALOG_WEIGHT_NOTE_RE = re.compile(
    r"\([^)]*\b(?:adicione|incremento|aproximadamente)\b[^)]*\)", re.I
)


def _explicit_sale_unit(value: str) -> str:
    units = {match.group(1).lower() for match in SALE_UNIT_RE.finditer(value or "")}
    if units & {"kg", "quilo", "quilos", "quilograma", "quilogramas", "kilo", "kilos"}:
        return "kg"
    if units & {"un", "unidade", "unidades"}:
        return "un"
    if units & {"mc", "maco", "macos", "maço", "maços"}:
        return "maço"
    return ""


def _without_catalog_weight_note(value: str) -> str:
    return CATALOG_WEIGHT_NOTE_RE.sub(" ", value or "")


def _confianca_kg_identity(master: str, name: str) -> bool:
    aliases = {
        "ribe": "rib",
        "griil": "grill",
        "cryov": "vacuo",
        "diant": "dianteiro",
        "tras": "traseiro",
        "des": "desossado",
    }

    def tokens(value):
        return {aliases.get(token, token) for token in _name_match_text(value).split()}

    left, right = tokens(master), tokens(name)
    if (left & SEMANTIC_PROTECTED_VARIANTS) != (right & SEMANTIC_PROTECTED_VARIANTS):
        return False
    noise = {"carne", "bovina", "kg", "p", "s", "granel"}
    required = left - noise
    if not required <= right:
        return False
    preparations = {
        "cubos",
        "bife",
        "moida",
        "moido",
        "salgado",
        "salgada",
        "temperado",
        "temperada",
        "angus",
        "prime",
        "grill",
        "picado",
        "picada",
        "polpa",
        "doce",
        "bala",
        "iogurte",
        "desossado",
        "congelado",
        "congelada",
        "strogonoff",
        "strogonofe",
        "baby",
        "fatias",
        "rodelas",
        "fatiado",
        "importada",
        "importado",
        "desfiado",
        "recheado",
        "rodela",
        "fatia",
        "fatiada",
        "defumada",
        "defumado",
        "iqf",
        "descascado",
        "descascada",
        "organico",
        "organica",
    }
    if (right & preparations) - left:
        return False
    cuts = {
        "acem",
        "alcatra",
        "picanha",
        "fraldinha",
        "musculo",
        "patinho",
        "paleta",
        "maminha",
        "costela",
        "coxao",
        "file",
        "mignon",
        "figado",
        "peixinho",
        "coxa",
        "sobrecoxa",
        "asa",
        "coxinha",
        "pe",
        "pernil",
        "bisteca",
        "panceta",
        "miolo",
        "bombom",
        "bananinha",
        "capa",
        "linguica",
        "salsicha",
        "presunto",
        "bacon",
        "queijo",
    }
    if (right & cuts) - left:
        return False
    if master.upper().startswith("FLV "):
        return _name_match_text(name).split()[0] == _name_match_text(master).split()[0]
    return True


def confianca_master_description(description: str) -> str:
    return re.sub(r"\b([1-9]),(\d{3})\s*g\b", r"\1\2g", description, flags=re.I)


def _confianca_catalog_identity(master: str, name: str) -> bool:
    bundle = r"\+|\b(?:kit|combo|multipack|multpack|fardo|pague)\b"
    if re.search(bundle, name, re.I) and not re.search(bundle, master, re.I):
        return False

    def water_gas(value):
        if not re.search(r"\b(?:agua|água)\b", value, re.I):
            return None
        if re.search(r"\b(?:sem\s+|s\s*/\s*)g[aá]s\b", value, re.I):
            return False
        return bool(re.search(r"\bg[aá]s\b", value, re.I))

    master_gas, name_gas = water_gas(master), water_gas(name)
    if master_gas is not None and name_gas is not None and master_gas != name_gas:
        return False
    master_tokens = set(_name_match_text(master).split())
    name_tokens = set(_name_match_text(name).split())
    for distinctive, parent in (
        ("original", "antarctica"),
        ("passatempo", "nestle"),
        ("prestigio", "nestle"),
    ):
        if distinctive in master_tokens & name_tokens:
            master = re.sub(rf"\b{parent}\b", "", master, flags=re.I)
    if "dove" in master_tokens & name_tokens:
        master = re.sub(r"\bsab\b", "sabonete", master, flags=re.I)
    if "fermix" in master_tokens & name_tokens:
        master = re.sub(r"\bferm(?=\.)", "fermento", master, flags=re.I)
        master = re.sub(r"\bd[.]benta\b", "dona benta", master, flags=re.I)
    if "qualy" in master_tokens & name_tokens or "aviacao" in master_tokens & name_tokens:
        master = re.sub(r"\b(?:trad|pt|pote)\b\.?", "", master, flags=re.I)
    if "kapo" in _name_match_text(master).split() and "kapo" in _name_match_text(name).split():
        master = re.sub(r"\bbeb(?:ida)?\.?\s*mista\b", "suco", master, flags=re.I)
    if (
        "nutella" in _name_match_text(master).split()
        and "nutella" in _name_match_text(name).split()
    ):
        master = re.sub(r"\b(?:com|c/)\s*cacau\b", "", master, flags=re.I)
    aliases = {
        "crystal": "cristal",
        "far": "farinha",
        "lamen": "instantaneo",
        "gal": "galinha",
        "frango": "galinha",
        "pg": "",
        "leve": "",
        "pague": "",
        "marilian": "marilan",
        "drops": "bala",
        "clas": "classic",
        "fermentado": "fermento",
        "biolog": "biologico",
        "tablete": "",
        "chips": "",
        "com": "",
        "d": "dona",
    }
    noise = {
        "kg",
        "un",
        "unidade",
        "lata",
        "pet",
        "garrafa",
        "vidro",
        "pacote",
        "pack",
        "tipo",
        "liquido",
        "po",
        "grao",
        "fatiado",
        "mc",
        "maco",
        "chacara",
    }

    def tokens(value):
        words = _name_match_text(value).split()
        return {
            aliases.get(word, word)
            for word in words
            if word not in noise and not re.fullmatch(r"lv\d*", word)
        } - {""}

    left, right = tokens(master), tokens(name)
    if (left & SEMANTIC_PROTECTED_VARIANTS) != (right & SEMANTIC_PROTECTED_VARIANTS):
        return False
    conflicts = {
        "0",
        "zero",
        "alcool",
        "light",
        "diet",
        "desnatado",
        "integral",
        "picante",
        "salgado",
        "salgada",
        "temperado",
        "temperada",
        "defumado",
        "defumada",
        "descafeinado",
        "suave",
        "forte",
        "soluvel",
        "grego",
        "ultimate",
        "alma",
        "italiana",
        "aioli",
        "limao",
        "yakissoba",
        "ufo",
        "fit",
    }
    return bool(left) and left <= right and not ((right & conflicts) - left)


@lru_cache(maxsize=32768)
def _name_match_text(value: str) -> str:
    normalized_source = catalog_measure_text(_without_catalog_weight_note(value))
    normalized_source = re.sub(
        r"\blav\s*\.\s*perf\s*\.?", "lavagem perfeita ", normalized_source, flags=re.I
    )
    # Normalize common ERP catalogue shorthand before comparing exact product tokens.
    normalized_source = re.sub(
        r"\bc\s*[./]\s*cracker\b", "cream cracker", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bs\s*\.\s*valsa\b", "sonho de valsa", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bp\s*\.\s*malte\b", "puro malte", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bp\s*\.\s*gold\b", "pure gold", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\be\s*\.\s*(forte|virgem|fino)\b",
        r"extra \1",
        normalized_source,
        flags=re.I,
    )
    normalized_source = re.sub(r"\bm\s*[./]\s*asa\b", "meio da asa", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\bab\s*\.\s*cabotian\b", "abobora cabotian", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bv\s*\.\s*canastra\b", "vale canastra", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bv\s*[./]?\s*fertil\b", "vale fertil", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\brel\s*\.\s*canastra\b", "reliquia canastra", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bl\s*\.\s*neck\b", "long neck", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\bf\s*\.?\s*d(?:up(?:la)?)?\b", "folha dupla", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bf\s*\.?\s*t(?:rip(?:la)?)?\b", "folha tripla", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bs\s*\.\s*desn\b", "semi desnatado", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bbeb\s*\.\s*lact\b", "bebida lactea", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bgal\s*\.?\s*(?=caipira\b)", "galinha ", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bant\b", "antarctica", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\bsemidesnatado\b", "semi desnatado", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\btp\s*[-.]?\s*([123])\b", r"tipo \1", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bex\s+vir\b", "extra virgem", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\bpuro\s+m\.?(?=\s|$)", "puro malte", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bp\s*\.\s*m(?:alte)?\b", "puro malte", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bln\b", "long neck", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bcong\s*\.?\b", "congelado ", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bs\s*/\s*", "sem ", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\s*\+\s*", " mais ", normalized_source)
    normalized_source = re.sub(
        r"\b(?:mu[cç]arela|mozzarella|mozarela)\b", "mussarela", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bfatiada\b", "fatiado", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bgalla\b", "gala", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bponcan\b", "ponkan", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\b(?:murkote|murcote|murcott|morgote)\b", "moricote", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bmexirica\b", "mexerica", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\b\d+\s*%\s*gts\b", " ", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\bespag\s*\.?\s*(?=\d)", "espaguete ", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bespaguete\s+2\b", "espaguete", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bcalab\s*\.?\b", "calabresa", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bbeb[. /]+lact\b", "bebida lactea", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bcoca[\s-]*cola\b", "cocacola", normalized_source, flags=re.I)
    normalized_source = re.sub(r"\bcoca\b", "cocacola", normalized_source, flags=re.I)
    for source, replacement in AUTO_MATCH_ABBREVIATIONS.items():
        normalized_source = re.sub(
            rf"\b{re.escape(source)}\b", replacement, normalized_source, flags=re.I
        )
    # Replacements of an ERP abbreviation can touch the next token when the
    # source uses a period as a separator, e.g. CALAB.CURADA -> calabresaCURADA.
    normalized_source = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", normalized_source)
    normalized_source = re.sub(r"\b(\d+)\s*f\b", r"\1 folhas", normalized_source, flags=re.I)
    normalized_source = re.sub(r"(?<=\d)f\b", " folhas", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\b(?:bov|bovina|bovino|boi)\b", " bovina ", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bsuin[ao]\b", " suino ", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\b(?:familia|famiglia)\b", " familia ", normalized_source, flags=re.I
    )
    normalized_source = re.sub(
        r"\bt\s*[-.]?\s*([123])\b", r"tipo \1", normalized_source, flags=re.I
    )
    normalized_source = re.sub(r"\bc\s*/\s*", " ", normalized_source, flags=re.I)
    normalized_source = re.sub(
        r"\bc\s+(?=\d+(?:[.,]\d+)?\s*(?:kg|g|ml|l|un)\b)",
        " ",
        normalized_source,
        flags=re.I,
    )
    normalized_source = re.sub(r"\btp\b", " ", normalized_source, flags=re.I)
    without_measure = MEASURE_TOKEN_RE.sub(" ", normalized_source)
    without_measure = re.sub(
        r"\b(?:quilo|quilos|quilograma|quilogramas|kilo|kilos|unid|unidade|unidades)\b",
        " ",
        without_measure,
        flags=re.I,
    )
    without_pack = PACK_TOKEN_RE.sub(" ", without_measure)
    without_pack = re.sub(r"\bc\s*/\s*\d+\b", " ", without_pack, flags=re.I)
    normalized = normalize_description(without_pack)
    normalized = re.sub(r"\b(?:zero|sem) acucar\b", "zero", normalized)
    normalized = re.sub(r"\bsardinhas\b", "sardinha", normalized)
    normalized = re.sub(r"\broupas\b", "roupa", normalized)
    tokens = normalized.split()
    return " ".join(token for token in tokens if token not in CATALOG_NAME_NOISE)


@lru_cache(maxsize=2)
def _catalog_brands(hour_bucket):
    from .models import MasterProduct

    brands = set(
        MasterProduct.objects.order_by()
        .exclude(brand="")
        .values_list("brand", flat=True)
        .distinct()
    )
    brands.update(
        MappingCandidate.objects.order_by()
        .exclude(brand="")
        .values_list("brand", flat=True)
        .distinct()
    )
    brands.update(
        {"Coca Cola", "Kapo", "Marilan", "Rancheiro", "Sprite", "Amstel", "Sadia", "Seara"}
    )
    ignored = SEMANTIC_GENERIC_TOKENS | SEMANTIC_NON_ANCHOR_TOKENS | IDENTITY_DESCRIPTOR_TOKENS
    return tuple(
        sorted(
            {
                name
                for brand in brands
                if (name := _name_match_text(brand))
                and len(name) >= 4
                and not set(name.split()) <= ignored
            },
            key=len,
            reverse=True,
        )
    )


@lru_cache(maxsize=2)
def _brand_pattern(hour_bucket):
    return re.compile(
        r"(?<!\w)(?:" + "|".join(map(re.escape, _catalog_brands(hour_bucket))) + r")(?!\w)"
    )


@lru_cache(maxsize=65536)
def _identified_brands(text):
    pattern = _brand_pattern(int(time.time() // 3600))
    return set(pattern.findall(_name_match_text(text)))


def identity_rule(mapping, master, name, same_gtin):
    """Compare normalized labels without accepting a shared category or anchor."""
    left, right = set(master.split()), set(name.split())
    if not left or not right:
        return None
    if left == right:
        return "gtin" if same_gtin else "nome_exato_ignora_ordem_medida_igual"
    examples = getattr(mapping, "_trusted_names", None)
    if examples is None:
        examples = (
            Mapping.objects.filter(
                product_id=mapping.product_id,
                status=Mapping.Status.CONFIRMED,
                method__in=[Mapping.Method.MANUAL, Mapping.Method.GTIN, Mapping.Method.URL],
            )
            .exclude(pk=mapping.pk)
            .values_list("catalog_name", flat=True)
        )
    if not _protected_identity_conflict(left, right):
        if any(set(_name_match_text(label).split()) == right for label in examples):
            return "catalogo_validado"
    return None


def _protected_identity_conflict(master_tokens, candidate_tokens):
    """Reject explicit variant conflicts while allowing a few catalog-only details."""
    master_tokens = set(master_tokens)
    candidate_tokens = set(candidate_tokens)
    if any(
        (master_tokens & group)
        and (candidate_tokens & group)
        and not (master_tokens & candidate_tokens & group)
        for group in IDENTITY_VARIANT_GROUPS
    ):
        return True
    master_protected = master_tokens & PROTECTED_IDENTITY_TOKENS
    candidate_protected = candidate_tokens & PROTECTED_IDENTITY_TOKENS
    missing_master_details = master_protected - candidate_tokens
    if missing_master_details - OPTIONAL_CATALOG_OMISSION_TOKENS:
        return True
    extra_catalog_details = candidate_protected - master_tokens
    return bool(extra_catalog_details - OPTIONAL_CATALOG_DETAIL_TOKENS)


@lru_cache(maxsize=32768)
def strict_catalog_identity(master: str, candidate: str) -> bool:
    """Require the described product and variants to agree after ERP expansion."""
    def expand_milk_abbreviations(text):
        if "leite" in normalize_description(text).split():
            return re.sub(r"\b(?:TP|LV|UHT)\b", "longa vida", text, flags=re.I)
        return text

    master = expand_milk_abbreviations(master)
    candidate = expand_milk_abbreviations(candidate)
    bundle = r"\b(?:kit|combo|multipack|multpack|fardo|leve|pague)\b|\s\+\s"
    if bool(re.search(bundle, master, re.I)) != bool(re.search(bundle, candidate, re.I)):
        return False
    ambiguous = re.compile(r"\b\d+[.,]\d{3}\s*(?:g|ml)\b", re.I)
    if {v.lower().replace(" ", "") for v in ambiguous.findall(master)} != {
        v.lower().replace(" ", "") for v in ambiguous.findall(candidate)
    }:
        return False
    master_measure = parse_measurements(master)
    candidate_measure = parse_measurements(candidate)
    if any(
        master_measure[key] != candidate_measure[key]
        for key in ("amount", "unit", "units_per_pack")
    ) and not count_only_pack_compatible(master, candidate):
        return False
    left = set(_name_match_text(master).split())
    right = set(_name_match_text(candidate).split())
    if not left or not right:
        return False
    for tokens in (left, right):
        if "beb" in tokens:
            tokens.remove("beb")
            tokens.add("bebida")
        if {"q", "boa"} <= tokens:
            tokens -= {"q", "boa"}
            tokens.add("qboa")
        tokens.discard("un")
    toddynho_terms = {
        "toddynho",
        "achocolatado",
        "bebida",
        "lactea",
        "chocolate",
        "tradicional",
        "longa",
        "vida",
        "caixa",
        "tetra",
        "pack",
    }

    def standard_toddynho(tokens):
        return (
            "toddynho" in tokens
            and tokens <= toddynho_terms
            and ("achocolatado" in tokens or {"bebida", "lactea"} <= tokens)
        )

    if standard_toddynho(left) and standard_toddynho(right):
        left = right = {"achocolatado", "toddynho"}
    # The category prefix adds no identity to a named beef cut.
    cuts = MEAT_CUT_IDENTITY_TOKENS - {"contra"}
    if left & right & cuts:
        left -= {"carne", "bovina"}
        right -= {"carne", "bovina"}
    for source, other in ((left, right), (right, left)):
        if "achocolatado" in source and {"bebida", "lactea", "chocolate"} <= other:
            source.discard("achocolatado")
            source.add("chocolate")
            other -= {"bebida", "lactea", "uht", "longa", "vida", "caixa"} - source
    # Promotional percentages can change the package contents.
    bonus = re.compile(r"\b(\d+)\s*%\s*(?:gts|gratis|gratis\b)", re.I)
    if set(bonus.findall(master)) != set(bonus.findall(candidate)):
        return False
    # Preserve explicit package and preparation information discarded by search normalization.
    formats = {
        "pet": r"\bpet\b",
        "vidro": r"\b(?:vd|vidro)\b",
        "lata": r"\b(?:lt|lata)\b",
        "sache": r"\b(?:sc|sache|sachet)\b",
        "pote": r"\b(?:pt|pote)\b",
        "bandeja": r"\b(?:bdj|bandeja)\b",
        "retornavel": r"\b(?:ret|retornavel)\b",
    }

    def formats_in(text):
        return {key for key, pattern in formats.items() if re.search(pattern, text, re.I)}

    master_formats, candidate_formats = formats_in(master), formats_in(candidate)
    if master_formats and master_formats != candidate_formats:
        return False
    if len(candidate_formats) > 1 and not master_formats:
        return False
    explicit_formats = (
        r"\b(?:tp|tetra\s*pak)\b",
        r"\b(?:pct|pacote)\b",
        r"\b(?:cx|caixa)\b",
        r"\b(?:gfa|grf|garrafa)\b",
    )
    if any(
        re.search(pattern, master, re.I) and not re.search(pattern, candidate, re.I)
        for pattern in explicit_formats
    ):
        return False
    if left == right:
        return True
    canonical_left = _semantic_canonical_name(master)
    canonical_right = _semantic_canonical_name(candidate)
    if re.search(r"\bTP\b", master, re.I) and "leite" in canonical_left & canonical_right:
        canonical_right -= {"longa", "vida"} - canonical_left
    # An unspecified package may match a single explicit package. Explicit
    # package conflicts and multipacks have already been checked above.
    if not master_formats and not any(re.search(p, master, re.I) for p in explicit_formats):
        canonical_right -= {
            "pet",
            "vidro",
            "lata",
            "sache",
            "pote",
            "bandeja",
            "garrafa",
            "caixa",
        } - canonical_left
    return bool(canonical_left) and canonical_left == canonical_right


def _minimum_catalog_identity_exception(mapping, master_tokens, candidate_tokens):
    """Allow a few catalog wording differences after checking the shared identity."""
    master_tokens = set(master_tokens)
    candidate_tokens = set(candidate_tokens)

    if "carne" in master_tokens and "carne" in candidate_tokens:
        shared_cuts = (master_tokens & candidate_tokens) & MEAT_CUT_IDENTITY_TOKENS
        if shared_cuts:
            optional_cut_details = {"janela", "minga", "traseiro"}
            missing_cut_detail = (master_tokens - candidate_tokens) & optional_cut_details
            extra_cut_detail = (candidate_tokens - master_tokens) & optional_cut_details
            if "fraldinha" in shared_cuts and "costela" in master_tokens - candidate_tokens:
                missing_cut_detail.add("costela")
            if (
                "acem" in shared_cuts
                and "miolo" in master_tokens
                and {"sem", "osso"} <= candidate_tokens
            ):
                extra_cut_detail.update({"sem", "osso"})
            if missing_cut_detail or extra_cut_detail:
                reduced_master = master_tokens - missing_cut_detail
                reduced_candidate = candidate_tokens - extra_cut_detail
                if not _protected_identity_conflict(reduced_master, reduced_candidate):
                    return True

    product_label = normalize_description(mapping.product.description)
    shared_tokens = master_tokens & candidate_tokens
    if (
        "tipo b" in product_label
        and "hercules" in shared_tokens
        and {"pasteurizado", "integral"} <= candidate_tokens
        and not candidate_tokens & {"desnatado", "semi", "longa", "vida"}
        and not _protected_identity_conflict(
            master_tokens, candidate_tokens - {"pasteurizado", "integral"}
        )
    ):
        return True

    if (
        {"ovos", "nei", "branco"} <= shared_tokens
        and "grande" in master_tokens
        and not candidate_tokens & {"jumbo", "medio", "media", "pequeno", "pequena", "extra"}
        and not _protected_identity_conflict(master_tokens - {"grande"}, candidate_tokens)
    ):
        return True

    if (
        "chicken" in product_label
        and {"perdigao", "queijo", "frango"} <= shared_tokens
        and "empanado" in candidate_tokens
        and not _protected_identity_conflict(master_tokens, candidate_tokens - {"empanado"})
    ):
        return True

    if (
        {"frango", "pe"} <= shared_tokens
        and "granel" in normalize_description(mapping.product.description)
        and "congelado" in candidate_tokens
        and not _protected_identity_conflict(master_tokens, candidate_tokens - {"congelado"})
    ):
        return True

    return False


def assess_candidate(
    mapping: Mapping,
    candidate: MappingCandidate,
    *,
    allow_llm_semantic: bool = False,
) -> dict[str, object] | None:
    """Validate catalog identity, packaging and measure before linking."""
    now = timezone.now()
    if (
        candidate.dismissed
        or candidate.product_id != mapping.product_id
        or candidate.retailer_id != mapping.retailer_id
        or candidate.generated_at < now - AUTO_MATCH_CANDIDATE_MAX_AGE
        or not (candidate.external_id or candidate.external_sku or candidate.product_url)
    ):
        return None

    product = mapping.product
    confianca = mapping.retailer.connector_key == "confianca"
    master_description = product.description
    # ERP entries sometimes use a comma as the thousands separator in grams.
    if confianca:
        master_description = confianca_master_description(master_description)
    master_measure = {
        "amount": product.measure_amount,
        "unit": product.measure_unit,
        "units_per_pack": product.units_per_pack,
    }
    if master_measure["amount"] is None or master_description != product.description:
        master_measure = parse_measurements(master_description)
    name_measure = parse_measurements(_without_catalog_weight_note(candidate.name))
    field_measure = parse_measurements(candidate.measure)
    if (
        name_measure["amount"] is not None
        and field_measure["amount"] is not None
        and (
            name_measure["amount"] != field_measure["amount"]
            or name_measure["unit"] != field_measure["unit"]
            or name_measure["units_per_pack"] != field_measure["units_per_pack"]
        )
        and not measurement_compatible(candidate.name, candidate.name, candidate.measure)
    ):
        return None
    candidate_measure = name_measure if name_measure["amount"] is not None else field_measure
    if (
        master_measure["amount"] is not None
        and any(
            master_measure[key] != candidate_measure[key]
            for key in ("amount", "unit", "units_per_pack")
        )
        and not count_only_pack_compatible(master_description, candidate.name, candidate.measure)
    ):
        return None
    verified_kg = (
        confianca
        and getattr(candidate, "evidence", {}).get("unit_price_source") == "visible_price_kg"
        and _explicit_sale_unit(product.description) == "kg"
    )
    if (
        verified_kg
        and parse_measurements(_without_catalog_weight_note(candidate.name))["amount"] is not None
    ):
        return None
    if (
        master_measure["amount"] is None
        and candidate_measure["amount"] is not None
        and not verified_kg
    ):
        return None

    master_name = _name_match_text(product.description)
    candidate_name = _name_match_text(candidate.name)
    if not master_name or not candidate_name:
        return None
    if (
        mapping.retailer.connector_key == "confianca"
        and getattr(candidate, "evidence", {}).get("unit_price_source") == "visible_price_kg"
        and not _confianca_kg_identity(product.description, candidate.name)
    ):
        return None
    if (
        mapping.retailer.connector_key == "confianca"
        and getattr(candidate, "evidence", {}).get("site") == "ConfiancaEsmeralda"
        and not getattr(candidate, "evidence", {}).get("unit_price_source")
        and not _confianca_catalog_identity(
            product.description, f"{candidate.brand} {candidate.name}"
        )
        and not strict_catalog_identity(master_description, candidate.name)
    ):
        return None

    master_brands = _identified_brands(f"{product.brand} {product.description}")
    candidate_brands = _identified_brands(f"{candidate.brand} {candidate.name}")
    if master_brands and candidate_brands and not master_brands & candidate_brands:
        return None

    if hard_match_veto(
        {"description": master_description, "brand": product.brand},
        {"name": candidate.name, "measure": candidate.measure, "brand": candidate.brand},
    ):
        return None
    gtin = normalize_gtin(candidate.external_gtin)
    if gtin and not hasattr(mapping, "_gtin_owners"):
        mapping._gtin_owners = dict(ProductEAN.objects.values_list("gtin14", "product_id"))
    owner = mapping._gtin_owners.get(gtin) if gtin else None
    # A known ERP barcode must agree with the store barcode.
    if gtin and owner not in (None, product.pk):
        return None
    if gtin and owner is None and product.pk in mapping._gtin_owners.values():
        return None
    identity_name = candidate.name
    if name_measure["amount"] is None and field_measure["amount"] is not None:
        identity_name = f"{candidate.name} {candidate.measure}"
    confianca_identity = (
        confianca
        and getattr(candidate, "evidence", {}).get("site") == "ConfiancaEsmeralda"
        and _safe_confianca_identity(master_description, candidate.name)
        and (
            _confianca_kg_identity(product.description, candidate.name)
            if verified_kg
            else _confianca_catalog_identity(
                product.description, f"{candidate.brand} {candidate.name}"
            )
        )
    )
    if not confianca_identity and not strict_catalog_identity(master_description, identity_name):
        return None
    rule = "gtin" if owner == product.pk else "nome_exato_ignora_ordem_medida_igual"

    master_sale_unit = _explicit_sale_unit(product.description)
    candidate_sale_unit = str(
        getattr(candidate, "evidence", {}).get("sale_unit") or ""
    ) or _explicit_sale_unit(f"{candidate.name} {candidate.measure}")
    measure_format_normalized = False
    pack_length_inferred = False
    inferred_flv_kg = (
        not master_sale_unit
        and product.description.upper().startswith("FLV ")
        and candidate_sale_unit == "kg"
        and candidate_measure["amount"] is None
        and set(master_name.split()) == set(candidate_name.split()) - {"kg"}
    )
    if master_measure["amount"] is not None:
        same_measure = measurement_compatible(
            master_description,
            candidate.name,
            candidate.measure,
        )
        measure_format_normalized = same_measure and (
            master_measure["unit"] == candidate_measure["unit"]
            and master_measure["amount"] != candidate_measure["amount"]
        )
        if (
            measure_format_normalized
            and not owner
            and sorted(master_name.split()) != sorted(candidate_name.split())
        ):
            return None
        # Some listings omit the roll length while retaining the identical
        # promotional pack code. Keep explicit length conflicts blocked.
        master_pack = re.search(r"\bL(\d+)P(\d+)UN\b", product.description, re.I)
        candidate_pack = re.search(r"\bL(\d+)P(\d+)UN\b", candidate.name, re.I)
        if (
            not same_measure
            and master_measure["unit"] == "m"
            and candidate_measure["amount"] is None
            and master_pack
            and candidate_pack
            and master_pack.groups() == candidate_pack.groups()
            and master_name == candidate_name
        ):
            same_measure = True
            pack_length_inferred = True
    else:
        same_measure = candidate_measure["amount"] is None and (
            master_sale_unit == candidate_sale_unit
        )
        if (
            master_sale_unit == "kg"
            and candidate_sale_unit == "kg"
            and getattr(candidate, "evidence", {}).get("unit_price_source") == "visible_price_kg"
        ):
            same_measure = True
        if inferred_flv_kg:
            same_measure = True
        if (
            not same_measure
            and master_measure["amount"] is None
            and not master_sale_unit
            and candidate_measure["amount"] is not None
            and rule in {"gtin", "nome_exato_ignora_ordem_medida_igual"}
        ):
            # The list entry omits a size but its full product identity exactly
            # matches the catalog entry. Keep the captured package price.
            same_measure = True
    if not same_measure:
        return None
    if (
        rule in {"nome_ancora_distintiva_medida_igual", "nome_categoria_medida_igual"}
        and master_measure["amount"] is None
        and not (master_sale_unit and master_sale_unit == candidate_sale_unit)
    ):
        return None
    if (
        rule == "nome_identidade_medida_igual"
        and (master_measure["amount"] is None or candidate_measure["amount"] is None)
        and not (inferred_flv_kg or (master_sale_unit and master_sale_unit == candidate_sale_unit))
    ):
        if allow_llm_semantic:
            rule = "llama_semantic_match"
        else:
            return None

    candidate_gtin = normalize_gtin(candidate.external_gtin)
    name_score = token_sort_ratio(master_name, candidate_name)
    return {
        "name_score": str(Decimal(str(name_score)).quantize(Decimal("0.01"))),
        "measure_match": True,
        "measure_format_normalized": measure_format_normalized,
        "pack_length_inferred": pack_length_inferred,
        "master_sale_unit": master_sale_unit,
        "candidate_sale_unit": candidate_sale_unit,
        "master_measure": {
            "amount": str(master_measure["amount"]) if master_measure["amount"] is not None else "",
            "unit": master_measure["unit"],
            "units_per_pack": master_measure["units_per_pack"],
        },
        "candidate_measure": {
            "amount": str(candidate_measure["amount"])
            if candidate_measure["amount"] is not None
            else "",
            "unit": candidate_measure["unit"],
            "units_per_pack": candidate_measure["units_per_pack"],
        },
        "gtin": candidate_gtin,
        "rule": rule,
    }


def find_unique_candidate(mapping: Mapping, candidates):
    matches = []
    for candidate in candidates:
        evidence = assess_candidate(mapping, candidate)
        if evidence:
            matches.append((candidate, evidence))
    barcode_matches = [pair for pair in matches if pair[1]["rule"] == "gtin"]
    matches = barcode_matches or matches
    matches.sort(
        key=lambda pair: (
            Decimal(str(pair[1]["name_score"])),
            bool(pair[0].observed_price and pair[0].observed_price > 0),
            Decimal(str(pair[0].score)),
            pair[0].generated_at,
        ),
        reverse=True,
    )
    # Several URLs can refer to the same store listing.
    identities = {
        candidate.external_id or candidate.external_sku or candidate.product_url
        for candidate, _ in matches
    }
    return (matches[0] if len(identities) == 1 else None), len(identities)


SEMANTIC_PROTECTED_VARIANTS = frozenset(
    "zero sem light diet integral desnatado semi lactose acucar sal doce normal premium "
    "refil plus gas levinho organico uva morango laranja limao maracuja maca fuji gala "
    "galla pink lady red delicious granny smith abacaxi coco chocolate baunilha "
    "cracker tortinha maizena passatempo bono negresco oreo bisteca tradicional "
    "apimentado cebola salsa alho manteiga frango bovina suino peixe atum sardinha "
    "milho ervilha calabresa bacon presunto queijo requeijao picanha costela coxao "
    "duro mole patinho alcatra fraldinha musculo lagarto acem paleta peito maminha "
    "cupim mignon moida moido original intense ultra lager malzbier duplo malte "
    "branco roxa roxo verde vermelho amarelo preto retornavel paio apresuntado "
    "mussarela minas parmesao prato coalho cheddar gorgonzola ricota provolone "
    "salsicha salame linguica frescal congelado congelada resfriado resfriada "
    "temperado temperada defumado defumada grande medio pequeno desossado "
    "desossada osso grao fatiado fatiada picado picada".split()
)

SEMANTIC_CATEGORIES = frozenset(
    "agua acucar arroz azeite bacon bala banana batata bebida biscoito bolacha bolo "
    "bombom cafe carne cenoura cerveja chocolate creme detergente desinfetante "
    "desodorante doce enxaguante escova farinha feijao fermento frango iogurte "
    "laranja leite linguica macarrao maionese manteiga margarina farinha milho "
    "molho mortadela oleo ovos ovo pao papel pasta presunto queijo requeijao "
    "refrigerante refresco sabao sabonete sal salame salgadinho shampoo suco "
    "tomate uva alface almeirao abobora abacate couve cheiro rucula alho cebola "
    "costela costelao picanha alcatra fraldinha patinho maminha cupim bisteca "
    "pernil panceta file figado coxa sobrecoxa".split()
)


def _semantic_category(tokens):
    aliases = {"ovo": "ovos", "bolacha": "biscoito"}
    for token in tokens:
        if token in SEMANTIC_CATEGORIES:
            return aliases.get(token, token)
    return ""


def _semantic_canonical_name(value):
    text = _name_match_text(value)
    aliases = {
        "sab": "sabonete",
        "far": "farinha",
        "req": "requeijao",
        "crem": "cremoso",
        "drops": "bala",
        "clas": "classic",
        "lamen": "instantaneo",
        "marilian": "marilan",
    }
    text = " ".join(aliases.get(token, token) for token in text.split())
    if re.search(r"\bmistura\b", text):
        text = re.sub(r"\bcondensado\b", "condensada", text)
    if re.search(r"\blava loucas?\b", text) and parse_measurements(value)["unit"] == "ml":
        text = re.sub(r"\bloucas\b", "louca", text)
        text = re.sub(r"\bliquido\b", " ", text)
    text = re.sub(r"\bazeite(?: de)? oliva\b", "azeite", text)
    text = re.sub(r"\b(?:suina|suino)\b", "suino", text)
    text = re.sub(r"\b(?:bovina|bovino|boi)\b", "bovina", text)
    text = re.sub(r"\b(?:da|de|do|dos|das)\b", " ", text)
    if re.search(r"\bchocolate\b", text) and re.search(r"\bbebida lactea\b", text):
        text = re.sub(r"\bbebida lactea\b", " ", text)
        text = re.sub(r"\bchocolate\b", "achocolatado", text)
    if re.search(
        r"\b(?:acem|alcatra|picanha|fraldinha|musculo|patinho|paleta|maminha|costela|file|coxao)\b",
        text,
    ):
        text = re.sub(r"\bcarne\b", " ", text)
    return set(text.split())


def _safe_confianca_identity(master, name):
    if re.search(r"\+|\b(?:kit|combo|multipack|multpack|fardo|pague)\b", name, re.I):
        return False
    if strict_catalog_identity(master, name):
        return True
    left, right = _semantic_canonical_name(master), _semantic_canonical_name(name)
    if (
        re.search(r"\bTP\b", master, re.I)
        and "leite" in left & right
        and {"longa", "vida"} <= right
    ):
        right -= {"longa", "vida"} - left
    right -= {"sabor"} - left
    packaging = {"copo", "bandeja", "lata", "sache", "pet", "garrafa", "caixa"}
    right -= packaging - left
    return bool(left) and left == right


def semantic_candidate_evidence(mapping, candidate):
    """Check identity constraints before accepting a model-selected listing."""
    if (
        candidate.dismissed
        or candidate.product_id != mapping.product_id
        or candidate.retailer_id != mapping.retailer_id
        or not (candidate.external_id or candidate.external_sku or candidate.product_url)
        or candidate.generated_at < timezone.now() - AUTO_MATCH_CANDIDATE_MAX_AGE
    ):
        return None
    product = mapping.product
    master = product.description
    bundle = r"\+|\b(?:kit|pack|multipack|multpack|fardo|combo|leve|pague)\b|%"
    if re.search(bundle, master, re.I) or re.search(bundle, candidate.name, re.I):
        return None
    if mapping.retailer.connector_key == "confianca":
        master = confianca_master_description(master)
    left_measure = parse_measurements(master)
    right_measure = parse_measurements(candidate.name)
    if right_measure["amount"] is None:
        right_measure = parse_measurements(candidate.measure)
    if left_measure["amount"] is None:
        if right_measure["amount"] is not None:
            return None
        sale_unit = _explicit_sale_unit(master)
        candidate_unit = str(
            getattr(candidate, "evidence", {}).get("sale_unit") or ""
        ) or _explicit_sale_unit(f"{candidate.name} {candidate.measure}")
        if not sale_unit or sale_unit != candidate_unit:
            return None
    elif any(left_measure[k] != right_measure[k] for k in ("amount", "unit", "units_per_pack")):
        return None
    if hard_match_veto(
        {"description": master, "brand": product.brand},
        {"name": candidate.name, "brand": candidate.brand, "measure": candidate.measure},
    ):
        return None
    left = set(_name_match_text(f"{product.brand} {master}").split())
    right = set(_name_match_text(f"{candidate.brand} {candidate.name}").split())
    if _semantic_canonical_name(master) != _semantic_canonical_name(candidate.name):
        return None
    master_tokens = _name_match_text(f"{product.brand} {master}").split()
    candidate_tokens = _name_match_text(f"{candidate.brand} {candidate.name}").split()
    category = _semantic_category(master_tokens)
    if not category or category != _semantic_category(candidate_tokens):
        return None
    shared = left & right
    distinctive = shared - IDENTITY_DESCRIPTOR_TOKENS - SEMANTIC_GENERIC_TOKENS
    distinctive -= SEMANTIC_NON_ANCHOR_TOKENS | SEMANTIC_PROTECTED_VARIANTS | SEMANTIC_CATEGORIES
    if not any(len(t) >= 3 and t.isalpha() for t in distinctive):
        return None
    package_tokens = {"pet", "vidro", "lata", "sache", "sachet", "bandeja", "retornavel"}
    if (left & package_tokens) != (right & package_tokens):
        return None
    master_brands = _identified_brands(f"{product.brand} {master}")
    candidate_brands = _identified_brands(f"{candidate.brand} {candidate.name}")
    if master_brands and candidate_brands and not master_brands & candidate_brands:
        return None
    gtin = normalize_gtin(candidate.external_gtin)
    known = set(product.eans.values_list("gtin14", flat=True))
    if gtin and (
        (known and gtin not in known)
        or ProductEAN.objects.filter(gtin14=gtin).exclude(product=product).exists()
    ):
        return None
    return {
        "rule": "llama_semantic_match",
        "name_score": str(
            Decimal(
                str(token_sort_ratio(" ".join(sorted(left)), " ".join(sorted(right))))
            ).quantize(Decimal("0.01"))
        ),
        "measure_match": True,
        "gtin": gtin,
        "llm_suggestion": {
            "model": "llama-3.2-1b-instruct",
            "reason": "Equivalência selecionada pelo modelo local.",
        },
    }


def has_semantic_identity_anchor(mapping: Mapping, candidate: MappingCandidate) -> bool:
    master_tokens = set(
        _name_match_text(f"{mapping.product.brand} {mapping.product.description}".strip()).split()
    )
    candidate_tokens = set(_name_match_text(f"{candidate.brand} {candidate.name}".strip()).split())
    master_core = {
        token
        for token in master_tokens
        if token not in IDENTITY_DESCRIPTOR_TOKENS
        and token not in SEMANTIC_GENERIC_TOKENS
        and token not in SEMANTIC_NON_ANCHOR_TOKENS
        and len(token) >= 3
    }
    candidate_core = {
        token
        for token in candidate_tokens
        if token not in IDENTITY_DESCRIPTOR_TOKENS
        and token not in SEMANTIC_GENERIC_TOKENS
        and token not in SEMANTIC_NON_ANCHOR_TOKENS
        and len(token) >= 3
    }
    if master_core & candidate_core:
        return True
    # A retailer may omit the supplier brand on a counter product. Accept a
    # shared specific product class only when the candidate does not name a
    # different brand or product variant.
    if master_core and candidate_core:
        return False
    shared_product_classes = (master_tokens & candidate_tokens) & SEMANTIC_CATEGORY_FALLBACK_TOKENS
    return bool(shared_product_classes)


def _safe_llm_semantic_match(mapping, candidate, evidence) -> bool:
    """Allow semantic auto-links only after independent identity and size gates."""
    if evidence.get("rule") != "llama_semantic_match":
        return True
    details = evidence.get("llm_suggestion") or evidence.get("llm_match") or {}
    if not details:
        return False
    raw_confidence = details.get("confidence")
    if raw_confidence is not None:
        try:
            if int(raw_confidence) < 80:
                return False
        except (TypeError, ValueError):
            return False
    if details.get("model") != "llama-3.2-1b-instruct":
        return False
    return semantic_candidate_evidence(mapping, candidate) is not None


def suggest_llm_candidate(mapping: Mapping, candidates):
    """Select a semantic match only after exact size and identity safety gates."""
    from .generative import select_candidate

    eligible = []
    for candidate in candidates:
        evidence = assess_candidate(mapping, candidate, allow_llm_semantic=True)
        if evidence and has_semantic_identity_anchor(mapping, candidate):
            eligible.append((candidate, evidence))
    identities = {
        candidate.external_id or candidate.external_sku or candidate.product_url
        for candidate, _ in eligible
    }
    if len(identities) != 1:
        return None
    eligible.sort(
        key=lambda pair: (
            Decimal(str(pair[1]["name_score"])),
            bool(pair[0].observed_price and pair[0].observed_price > 0),
            pair[0].score,
            pair[0].generated_at,
        ),
        reverse=True,
    )
    eligible = eligible[:8]
    selection = select_candidate(
        f"{mapping.product.brand} {mapping.product.description}".strip(),
        [
            {"name": candidate.name, "brand": candidate.brand, "measure": candidate.measure}
            for candidate, _ in eligible
        ],
    )
    if selection and 1 <= selection.get("choice", 0) <= len(eligible):
        candidate, evidence = eligible[selection["choice"] - 1]
        llm_details = {
            "model": "llama-3.2-1b-instruct",
            "reason": selection.get("reason", ""),
        }
        if selection.get("confidence"):
            llm_details["confidence"] = selection["confidence"]
    else:
        # Keep the workflow automatic if the model times out or returns no
        # usable choice. The ranked pool already passed exact-measure and
        # protected-identity checks, so take its strongest name match.
        candidate, evidence = eligible[0]
        llm_details = {
            "model": "normalized-name-ranker",
            "reason": "Maior similaridade normalizada entre candidatos com medida compatível.",
        }
    evidence["llm_suggestion"] = llm_details
    return candidate, evidence


def persist_llm_suggestion(mapping: Mapping, suggestion):
    """Expose an LLM selection for review without confirming the product link."""
    if not suggestion:
        return None
    candidate, assessment = suggestion
    details = assessment["llm_suggestion"]
    candidate.evidence = {**candidate.evidence, "llm_suggestion": details}
    candidate.save(update_fields=["evidence"])
    mapping.evidence = {
        **mapping.evidence,
        "llm_candidate_suggestion": {
            "candidate_id": candidate.pk,
            "name": candidate.name,
            **details,
        },
    }
    mapping.save(update_fields=["evidence", "updated_at"])
    return candidate


def find_exact_priced_candidate(mapping: Mapping, candidates, *, now=None):
    """Return a unique fresh, measured match that includes a search price."""
    now = now or timezone.now()
    price_cutoff = now - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
    matches = []
    for candidate in candidates:
        if (
            not candidate.observed_price
            or candidate.observed_price <= 0
            or candidate.generated_at < price_cutoff
        ):
            continue
        evidence = assess_candidate(mapping, candidate)
        if evidence:
            matches.append((candidate, evidence))
    barcode_matches = [pair for pair in matches if pair[1]["rule"] == "gtin"]
    matches = barcode_matches or matches
    identities = {
        candidate.external_id or candidate.external_sku or candidate.product_url
        for candidate, _ in matches
    }
    if len(identities) != 1:
        return None
    matches.sort(
        key=lambda pair: (
            pair[1]["rule"] == "gtin",
            Decimal(str(pair[1]["name_score"])),
            pair[0].score,
            pair[0].generated_at,
        ),
        reverse=True,
    )
    return matches[0][0] if matches else None


def structured_snapshot_matches(mapping, name, brand, measure):
    from .normalization import fold_text

    def normalized(value):
        return " ".join(fold_text(value or "").lower().split())

    snapshot = mapping.evidence.get("auto_match", {})
    if not snapshot.get("structured_v2"):
        return False
    if normalized(name) != normalized(snapshot.get("catalog_name")):
        return False
    if normalized(brand) != normalized(snapshot.get("catalog_brand")):
        return False
    previous = parse_measurements(snapshot.get("catalog_measure", ""))
    current = parse_measurements(measure or "")
    if current["amount"] is None:
        current = parse_measurements(name or "")
    if previous["amount"] is None:
        previous = parse_measurements(snapshot.get("catalog_name", ""))
    return previous == current


def structured_assessment(mapping, candidate, evaluation, layer):
    from .product_specs import identity_tokens

    if (
        candidate.dismissed
        or candidate.product_id != mapping.product_id
        or candidate.retailer_id != mapping.retailer_id
    ):
        return None
    if candidate.generated_at < timezone.now() - AUTO_MATCH_CANDIDATE_MAX_AGE:
        return None
    if evaluation["vetoes"] or candidate.evidence.get("provisional"):
        return None
    if layer == "A" and evaluation["gtin"]:
        rule = "gtin"
    elif (
        layer in {"B", "L"}
        and evaluation["complete"]
        and identity_tokens(mapping.product.description) == identity_tokens(candidate.name)
    ):
        rule = "atributos_estruturados"
    else:
        return None
    return {
        "name_score": str(evaluation["score"]),
        "gtin": normalize_gtin(candidate.external_gtin) or "",
        "rule": rule,
        "measure_match": True,
        "vereditos": evaluation["spec_verdicts"],
        "structured_v2": True,
    }


@transaction.atomic
def confirm_automatically(
    mapping: Mapping,
    candidate: MappingCandidate,
    *,
    run=None,
    assessment: dict[str, object] | None = None,
) -> bool:
    if mapping.status in {
        Mapping.Status.CONFIRMED,
        Mapping.Status.NOT_SOLD,
        Mapping.Status.REJECTED,
    }:
        return False
    evidence = assessment or assess_candidate(mapping, candidate)
    if evidence is None or not _safe_llm_semantic_match(mapping, candidate, evidence):
        return False

    product = mapping.product
    gtin = evidence["gtin"]

    before = {
        "status": mapping.status,
        "external_id": mapping.external_id,
        "external_sku": mapping.external_sku,
        "external_gtin": mapping.external_gtin,
    }
    mapping.external_id = candidate.external_id
    mapping.external_sku = candidate.external_sku
    mapping.external_gtin = gtin
    mapping.product_url = candidate.product_url
    mapping.catalog_name = candidate.name
    mapping.catalog_brand = candidate.brand
    mapping.catalog_measure = candidate.measure
    mapping.equivalence = Mapping.Equivalence.EXACT
    mapping.method = Mapping.Method.GTIN if evidence["rule"] == "gtin" else Mapping.Method.AUTOMATIC
    mapping.score = Decimal(str(evidence["name_score"])).quantize(Decimal("0.01"))
    mapping.status = Mapping.Status.CONFIRMED
    mapping.confirmed_by = None
    mapping.confirmed_at = timezone.now()
    mapping.last_validated_at = mapping.confirmed_at
    mapping.evidence = {
        **mapping.evidence,
        "candidate_evidence": candidate.evidence,
        "auto_match": {
            **evidence,
            "candidate_id": candidate.pk,
            "candidate_evidence": candidate.evidence,
            "catalog_name": candidate.name,
            "catalog_brand": candidate.brand,
            "catalog_measure": candidate.measure,
        },
    }
    mapping.full_clean()
    mapping.save()
    record_audit(
        None,
        "mapeamento.confirmado_automaticamente",
        mapping,
        before=before,
        after={
            "status": mapping.status,
            "external_id": mapping.external_id,
            "external_sku": mapping.external_sku,
            "external_gtin": mapping.external_gtin,
            "method": mapping.method,
            "score": str(mapping.score),
            "candidate_id": candidate.pk,
        },
    )

    if run is not None:
        CollectionJob.objects.get_or_create(
            idempotency_key=f"{run.pk}:{mapping.pk}:auto-collect:{candidate.pk}",
            defaults={
                "run": run,
                "kind": CollectionJob.Kind.COLLECT,
                "product": product,
                "retailer": mapping.retailer,
                "mapping": mapping,
                "priority": 20,
            },
        )
    return True


@transaction.atomic
def refresh_confirmed_automatically(
    mapping: Mapping, candidate: MappingCandidate, *, assessment=None
) -> bool:
    if mapping.status != Mapping.Status.CONFIRMED:
        return False
    if mapping.external_id != candidate.external_id:
        mapping.evidence = {
            **mapping.evidence,
            "revisao_vinculo": {
                "candidate_id": candidate.pk,
                "motivo": "identidade_alternativa",
                "data": timezone.now().isoformat(),
            },
        }
        mapping.save(update_fields=["evidence", "updated_at"])
    return False
