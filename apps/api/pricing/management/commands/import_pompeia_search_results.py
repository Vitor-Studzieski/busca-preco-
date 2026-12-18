import csv
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from pricing.models import Mapping, MappingCandidate, MasterProduct, Retailer
from pricing.normalization import normalize_gtin

DEFAULT_SOURCE = settings.PROJECT_ROOT / "cotacao_pompeia_l02_2026-12-10.csv"
SOURCE_NAME = "pompeia-search-csv"
CONFIDENCE_SCORES = {
    "Alta confiança": Decimal("100"),
    "Provável": Decimal("80"),
    "Revisar": Decimal("60"),
}


def decimal_or_none(value: str) -> Decimal | None:
    cleaned = (value or "").strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation as error:
        raise CommandError(f"Preço inválido no arquivo: {value!r}.") from error


class Command(BaseCommand):
    help = "Importa para revisão os resultados nominais da busca do Supermercado Pompéia."

    def add_arguments(self, parser):
        parser.add_argument("--arquivo", type=Path, default=DEFAULT_SOURCE)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        source_path: Path = options["arquivo"]
        if not source_path.exists():
            raise CommandError(f"Arquivo não encontrado: {source_path}")

        with source_path.open(encoding="utf-8-sig", newline="") as source:
            rows = list(csv.DictReader(source, delimiter=";"))
        if not rows:
            raise CommandError("O arquivo da busca da Pompéia está vazio.")

        required_fields = {
            "codigo_erp_origem",
            "produto_origem",
            "produto_pompeia",
            "sku_pompeia",
            "ean_pompeia",
            "status_correspondencia",
            "preco_base_brl",
            "preco_oferta_brl",
            "condicao_oferta",
            "url_busca",
        }
        if not required_fields.issubset(rows[0]):
            missing = ", ".join(sorted(required_fields - set(rows[0])))
            raise CommandError(f"Colunas obrigatórias ausentes: {missing}.")

        retailer = Retailer.objects.filter(slug="pompeia-l02").first()
        if not retailer:
            raise CommandError("A unidade Super Pompéia, Loja 02 não está cadastrada.")

        seen_codes: set[str] = set()
        status_counts: Counter[str] = Counter()
        created_candidates = 0
        updated_candidates = 0
        missing_products: list[str] = []

        with transaction.atomic():
            for row_number, row in enumerate(rows, start=2):
                erp_code = (row.get("codigo_erp_origem") or "").strip()
                source_status = (row.get("status_correspondencia") or "").strip()
                if not erp_code or erp_code in seen_codes:
                    raise CommandError(f"Código ERP vazio ou repetido na linha {row_number}.")
                seen_codes.add(erp_code)
                if source_status not in {*CONFIDENCE_SCORES, "Não localizado"}:
                    raise CommandError(
                        f"Status desconhecido na linha {row_number}: {source_status!r}."
                    )
                status_counts[source_status] += 1

                product = MasterProduct.objects.filter(erp_code=erp_code).first()
                if not product:
                    missing_products.append(erp_code)
                    continue

                mapping, _ = Mapping.objects.get_or_create(
                    product=product,
                    retailer=retailer,
                    defaults={"status": Mapping.Status.UNRESOLVED},
                )
                regular_price = decimal_or_none(row.get("preco_base_brl", ""))
                offer_price = decimal_or_none(row.get("preco_oferta_brl", ""))
                search_evidence = {
                    "import_source": SOURCE_NAME,
                    "source_status": source_status,
                    "source_product_name": (row.get("produto_pompeia") or "").strip(),
                    "source_sku": (row.get("sku_pompeia") or "").strip(),
                    "source_gtin": normalize_gtin(row.get("ean_pompeia") or ""),
                    "search_url": (row.get("url_busca") or "").strip(),
                    "regular_price": str(regular_price) if regular_price is not None else "",
                    "promotional_price": str(offer_price) if offer_price is not None else "",
                    "promotion_condition": (row.get("condicao_oferta") or "").strip(),
                    "source_file": source_path.name,
                }

                if not options["dry_run"]:
                    mapping.evidence = {**mapping.evidence, "pompeia_search": search_evidence}
                    if source_status != "Não localizado" and mapping.status in {
                        Mapping.Status.UNRESOLVED,
                        Mapping.Status.REJECTED,
                    }:
                        mapping.status = Mapping.Status.CANDIDATE
                    mapping.save(update_fields=["evidence", "status", "updated_at"])

                if source_status == "Não localizado":
                    continue

                sku = (row.get("sku_pompeia") or "").strip()
                name = (row.get("produto_pompeia") or "").strip()
                if not sku or not name:
                    raise CommandError(f"A linha {row_number} está sem nome ou SKU da Pompéia.")

                candidate = (
                    MappingCandidate.objects.filter(
                        product=product,
                        retailer=retailer,
                    )
                    .filter(Q(external_id=sku) | Q(external_sku=sku))
                    .order_by("id")
                    .first()
                )
                if options["dry_run"]:
                    if candidate:
                        updated_candidates += 1
                    else:
                        created_candidates += 1
                    continue

                if candidate:
                    updated_candidates += 1
                else:
                    created_candidates += 1
                    candidate = MappingCandidate(product=product, retailer=retailer)

                candidate.external_id = sku
                candidate.external_sku = sku
                candidate.external_gtin = search_evidence["source_gtin"]
                candidate.name = name
                candidate.score = CONFIDENCE_SCORES[source_status]
                candidate.reasons = [f"Busca nominal na Pompéia: {source_status}."]
                candidate.vetoes = []
                candidate.observed_price = offer_price or regular_price
                candidate.evidence = {**candidate.evidence, **search_evidence}
                candidate.save()

            if missing_products:
                raise CommandError(
                    "Produtos não encontrados na lista mestre: " + ", ".join(missing_products)
                )
            if options["dry_run"]:
                transaction.set_rollback(True)

        action = "Prévia" if options["dry_run"] else "Importação concluída"
        details = ", ".join(f"{status}: {count}" for status, count in sorted(status_counts.items()))
        self.stdout.write(
            f"{action}: {len(rows)} produtos da Pompéia ({details}); "
            f"{created_candidates} candidato(s) novo(s), {updated_candidates} atualizado(s)."
        )
