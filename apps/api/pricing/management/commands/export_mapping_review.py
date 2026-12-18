from collections import defaultdict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from pricing.auto_mapping import AUTO_MATCH_CANDIDATE_MAX_AGE, assess_candidate
from pricing.models import ListItem, Mapping, MappingCandidate, ProductList, Retailer
from pricing.normalization import hard_match_veto

FINAL_MAPPING_STATUSES = {
    Mapping.Status.CONFIRMED,
    Mapping.Status.NOT_SOLD,
    Mapping.Status.REJECTED,
}

REVIEW_ACTIONS = ("Confirmar", "Produto diferente", "Não vende", "Pesquisar novamente")


class Command(BaseCommand):
    help = "Exporta os vínculos que ainda precisam de revisão humana para uma planilha."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, required=True)
        parser.add_argument("--output", type=Path, required=True)
        parser.add_argument("--max-candidates", type=int, default=5)

    def handle(self, *args, **options):
        try:
            product_list = ProductList.objects.get(pk=options["list_id"])
        except ProductList.DoesNotExist as error:
            raise CommandError("Lista de produtos não encontrada.") from error

        max_candidates = options["max_candidates"]
        if max_candidates < 1:
            raise CommandError("--max-candidates precisa ser pelo menos 1.")

        items = list(
            ListItem.objects.filter(
                product_list=product_list,
                active=True,
                product__active=True,
            )
            .select_related("product")
            .order_by("position", "id")
        )
        retailers = list(Retailer.objects.filter(active=True).order_by("order", "name"))
        product_ids = [item.product_id for item in items]
        mapping_by_pair = {
            (mapping.product_id, mapping.retailer_id): mapping
            for mapping in Mapping.objects.filter(
                product_id__in=product_ids,
                retailer__in=retailers,
            ).select_related("product", "retailer")
        }

        pending_mappings = [
            mapping
            for mapping in mapping_by_pair.values()
            if mapping.status not in FINAL_MAPPING_STATUSES
        ]
        cutoff = timezone.now() - AUTO_MATCH_CANDIDATE_MAX_AGE
        candidates_by_pair = defaultdict(list)
        for candidate in MappingCandidate.objects.filter(
            product_id__in=product_ids,
            retailer__in=retailers,
            dismissed=False,
            generated_at__gte=cutoff,
        ).select_related("product", "retailer"):
            candidates_by_pair[(candidate.product_id, candidate.retailer_id)].append(candidate)

        rows = []
        pending_with_candidates = 0
        pending_without_candidates = 0
        for mapping in sorted(
            pending_mappings,
            key=lambda row: (row.product_id, row.retailer.order, row.pk),
        ):
            pair_candidates = candidates_by_pair[(mapping.product_id, mapping.retailer_id)]
            pair_candidates.sort(key=lambda candidate: self._candidate_sort_key(mapping, candidate))
            if pair_candidates:
                pending_with_candidates += 1
                candidates = pair_candidates[:max_candidates]
            else:
                pending_without_candidates += 1
                candidates = [None]

            for rank, candidate in enumerate(candidates, start=1):
                rows.append(self._review_row(mapping, candidate, rank))

        output = options["output"]
        output.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook()
        guide = workbook.active
        guide.title = "Leia primeiro"
        guide_rows = [
            ["Lista", product_list.name],
            ["Gerada em", timezone.localtime(timezone.now()).strftime("%d/%m/%Y %H:%M %Z")],
            ["Produtos ativos", len(items)],
            ["Mercados ativos", len(retailers)],
            ["Combinações para revisar", len(pending_mappings)],
            ["Combinações com candidatos recentes", pending_with_candidates],
            ["Combinações sem candidato recente", pending_without_candidates],
            ["Linhas de candidatos exportadas", len(rows)],
            [
                "Como revisar",
                "Marque uma ação na linha do candidato. Se confirmar, marque apenas o candidato "
                "correto daquela combinação ERP/mercado.",
            ],
            [
                "Preço observado",
                "Preço visto durante a busca do catálogo. Ele só passa a ser preço comparável "
                "depois que o vínculo do produto for confirmado e uma coleta direta ocorrer.",
            ],
            [
                "Pontuação",
                "É uma similaridade textual do sistema, não uma probabilidade de acerto.",
            ],
            [
                "Critério automático",
                "O sistema aceita nome idêntico após normalização, mesmo com ordem diferente, "
                "e medida igual. GTIN e marca em campo separado não são exigidos. "
                "As linhas desta aba ficaram fora desse critério e aguardam decisão.",
            ],
            [
                "Sem candidato",
                "A busca recente não encontrou opção. Isso não confirma que o mercado não venda "
                "o item; pesquise o produto ou marque 'Pesquisar novamente'.",
            ],
            [
                "Importar decisões",
                "Depois de marcar as decisões na coluna A e salvar o arquivo, valide com "
                "import_mapping_review --list-id ID --input ARQUIVO.xlsx --dry-run. "
                "Remova --dry-run para aplicar as escolhas e enfileirar coletas/buscas.",
            ],
        ]
        for row in guide_rows:
            guide.append(row)
        guide.column_dimensions["A"].width = 34
        guide.column_dimensions["B"].width = 110
        for cell in guide[1]:
            cell.fill = PatternFill("solid", fgColor="176B4D")
            cell.font = Font(color="FFFFFF", bold=True)
        for row in range(1, guide.max_row + 1):
            guide.cell(row, 1).font = Font(bold=True, color="153C2D")
            guide.cell(row, 2).alignment = Alignment(vertical="top", wrap_text=True)
            guide.row_dimensions[row].height = 34 if row >= 9 else 22

        review = workbook.create_sheet("Revisão manual")
        headers = [
            "Decisão manual",
            "ID do vínculo",
            "ID do candidato",
            "Código ERP",
            "Produto da lista",
            "Marca da lista",
            "Medida da lista",
            "Mercado",
            "Status atual",
            "Opção",
            "Produto encontrado",
            "Marca encontrada",
            "Medida encontrada",
            "Preço observado na busca",
            "Pontuação textual",
            "GTIN/EAN do mercado (informativo)",
            "ID externo",
            "SKU",
            "Motivos da busca",
            "Diferença de medida detectada",
            "Link do produto",
            "Consultado em",
            "Chave ERP/mercado",
        ]
        review.append(headers)
        action_validation = DataValidation(
            type="list",
            formula1=f'"{",".join(REVIEW_ACTIONS)}"',
            allow_blank=True,
        )
        review.add_data_validation(action_validation)

        for row_index, row in enumerate(rows, start=2):
            review.append(row)
            action_validation.add(review.cell(row_index, 1))
            if row[20]:
                url_cell = review.cell(row_index, 21)
                url_cell.hyperlink = row[20]
                url_cell.style = "Hyperlink"

        header_fill = PatternFill("solid", fgColor="176B4D")
        for cell in review[1]:
            cell.fill = header_fill
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        review.freeze_panes = "D2"
        review.auto_filter.ref = review.dimensions
        review.row_dimensions[1].height = 36
        widths = {
            1: 22,
            2: 12,
            3: 14,
            4: 14,
            5: 38,
            6: 20,
            7: 18,
            8: 28,
            9: 24,
            10: 10,
            11: 42,
            12: 20,
            13: 18,
            14: 20,
            15: 18,
            16: 18,
            17: 18,
            18: 18,
            19: 48,
            20: 34,
            21: 70,
            22: 20,
            23: 22,
        }
        for column, width in widths.items():
            review.column_dimensions[review.cell(1, column).column_letter].width = width
        for row_index in range(2, review.max_row + 1):
            for column in range(1, review.max_column + 1):
                review.cell(row_index, column).alignment = Alignment(
                    vertical="top",
                    wrap_text=column in {5, 11, 19, 20, 21},
                )
            review.cell(row_index, 14).number_format = '"R$" #,##0.00'

        workbook.save(output)
        self.stdout.write(
            self.style.SUCCESS(
                f"Revisão exportada: {output}. "
                f"{len(pending_mappings)} combinação(ões) pendente(s), "
                f"{len(rows)} linha(s) de candidato."
            )
        )

    @staticmethod
    def _candidate_sort_key(mapping, candidate):
        match_is_safe = assess_candidate(mapping, candidate) is not None
        return (
            not match_is_safe,
            -float(candidate.score),
            candidate.observed_price is None,
            -candidate.generated_at.timestamp(),
            candidate.pk,
        )

    @staticmethod
    def _review_row(mapping, candidate, rank):
        product = mapping.product
        measure = ""
        if product.measure_amount is not None:
            measure = f"{product.measure_amount.normalize()} {product.measure_unit}".strip()
        if product.units_per_pack > 1:
            measure = f"{product.units_per_pack} x {measure}".strip()
        if product.packaging:
            measure = f"{measure} ({product.packaging})".strip()

        candidate_name = candidate.name if candidate else ""
        candidate_brand = candidate.brand if candidate else ""
        candidate_measure = candidate.measure if candidate else ""
        price = float(candidate.observed_price) if candidate and candidate.observed_price else None
        candidate_score = float(candidate.score) if candidate else None
        candidate_gtin = candidate.external_gtin if candidate else ""
        external_id = candidate.external_id if candidate else ""
        external_sku = candidate.external_sku if candidate else ""
        reasons = "; ".join(str(value) for value in candidate.reasons) if candidate else ""
        all_vetoes = list(candidate.vetoes) if candidate else []
        if candidate:
            all_vetoes.extend(
                hard_match_veto(
                    {"description": product.description, "brand": product.brand},
                    {
                        "name": candidate.name,
                        "brand": candidate.brand,
                        "measure": candidate.measure,
                    },
                )
            )
        vetoes = [
            str(value)
            for value in all_vetoes
            if "medida" in str(value).lower() or "embalagem" in str(value).lower()
        ]
        vetoes = "; ".join(dict.fromkeys(str(value) for value in vetoes))
        product_url = candidate.product_url if candidate else ""
        consulted_at = (
            timezone.localtime(candidate.generated_at).strftime("%d/%m/%Y %H:%M")
            if candidate
            else ""
        )
        return [
            "",
            mapping.pk,
            candidate.pk if candidate else "",
            product.erp_code,
            product.description,
            product.brand,
            measure,
            mapping.retailer.name,
            mapping.get_status_display(),
            rank if candidate else "",
            candidate_name,
            candidate_brand,
            candidate_measure,
            price,
            candidate_score,
            candidate_gtin,
            external_id,
            external_sku,
            reasons,
            vetoes,
            product_url,
            consulted_at,
            f"{product.pk}:{mapping.retailer_id}",
        ]
