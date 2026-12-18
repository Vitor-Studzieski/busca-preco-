from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from pricing.models import (
    CollectionJob,
    CollectionRun,
    ListItem,
    Mapping,
    MappingCandidate,
    ProductList,
    Retailer,
)
from pricing.normalization import hard_match_veto, normalize_description


class Command(BaseCommand):
    help = "Exporta uma lista de produtos com preços e candidatos por mercado."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, required=True)
        parser.add_argument("--output", type=Path, required=True)

    def handle(self, *args, **options):
        try:
            product_list = ProductList.objects.get(pk=options["list_id"])
        except ProductList.DoesNotExist as error:
            raise CommandError("Lista de produtos não encontrada.") from error

        output = options["output"]
        output.parent.mkdir(parents=True, exist_ok=True)
        items = list(
            ListItem.objects.filter(product_list=product_list, active=True, product__active=True)
            .select_related("product")
            .order_by("position", "id")
        )
        retailers = list(Retailer.objects.filter(active=True).order_by("order", "name"))
        product_ids = [item.product_id for item in items]
        pair_mappings = {
            (mapping.product_id, mapping.retailer_id): mapping
            for mapping in Mapping.objects.filter(product_id__in=product_ids).select_related(
                "current_price__observation"
            )
        }
        candidates_by_pair = defaultdict(list)
        candidates = MappingCandidate.objects.filter(
            product_id__in=product_ids,
            retailer__in=retailers,
            dismissed=False,
        ).select_related("product", "retailer")
        for candidate in candidates:
            candidates_by_pair[(candidate.product_id, candidate.retailer_id)].append(candidate)
        candidate_pair_count = sum(
            bool(candidates_by_pair.get((item.product_id, retailer.id)))
            for item in items
            for retailer in retailers
        )
        candidate_count = sum(len(pair) for pair in candidates_by_pair.values())

        run = (
            CollectionRun.objects.filter(product_list=product_list).order_by("-created_at").first()
        )
        jobs_by_pair = (
            {
                (job.product_id, job.retailer_id): job
                for job in CollectionJob.objects.filter(run=run)
            }
            if run
            else {}
        )
        workbook = Workbook()
        matrix = workbook.active
        matrix.title = "Preços observados"
        matrix.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
        matrix.cell(1, 1, "Produto mestre")
        matrix.cell(2, 1, "Código ERP")
        matrix.cell(2, 2, "Produto da lista")
        for index, retailer in enumerate(retailers):
            first_column = 3 + index * 4
            matrix.merge_cells(
                start_row=1,
                start_column=first_column,
                end_row=1,
                end_column=first_column + 3,
            )
            matrix.cell(1, first_column, retailer.name)
            matrix.cell(2, first_column, "Preço regular")
            matrix.cell(2, first_column + 1, "Promoção")
            matrix.cell(2, first_column + 2, "Clube")
            matrix.cell(2, first_column + 3, "Situação")

        strict_exact_count = 0
        fresh_price_count = 0
        for item in items:
            row_number = matrix.max_row + 1
            matrix.cell(row_number, 1, item.product.erp_code)
            matrix.cell(row_number, 2, item.product.description)
            for index, retailer in enumerate(retailers):
                price_column = 3 + index * 4
                promotion_column = price_column + 1
                club_column = price_column + 2
                status_column = price_column + 3
                key = (item.product_id, retailer.id)
                mapping = pair_mappings.get(key)
                pair_candidates = candidates_by_pair.get(key, [])
                job = jobs_by_pair.get(key)
                exact_candidates = [
                    candidate
                    for candidate in pair_candidates
                    if candidate.observed_price
                    and candidate.observed_price > 0
                    and normalize_description(candidate.name) == item.product.normalized_description
                    and not hard_match_veto(
                        {"description": item.product.description, "brand": item.product.brand},
                        {
                            "name": candidate.name,
                            "brand": candidate.brand,
                            "measure": candidate.measure,
                        },
                    )
                ]
                observation = None
                if mapping and mapping.status == Mapping.Status.CONFIRMED:
                    try:
                        observation = mapping.current_price.observation
                    except Mapping.current_price.RelatedObjectDoesNotExist:
                        observation = None

                if (
                    observation
                    and observation.status == observation.Status.SUCCESS
                    and observation.regular_price
                    and observation.regular_price > 0
                ):
                    matrix.cell(row_number, price_column, float(observation.regular_price))
                    if observation.promotional_price:
                        matrix.cell(
                            row_number,
                            promotion_column,
                            float(observation.promotional_price),
                        )
                    if observation.club_price:
                        matrix.cell(row_number, club_column, float(observation.club_price))
                    age = timezone.now() - observation.observed_at
                    if age <= timedelta(hours=settings.PRICING_STALE_PRICE_HOURS):
                        matrix.cell(
                            row_number,
                            status_column,
                            "Confirmado; coletado "
                            f"{timezone.localtime(observation.observed_at):%d/%m %H:%M}",
                        )
                        fresh_price_count += 1
                    else:
                        matrix.cell(row_number, status_column, "Confirmado; preço desatualizado")
                elif mapping and mapping.status in {
                    Mapping.Status.DIVERGENT,
                    Mapping.Status.NOT_SOLD,
                    Mapping.Status.REJECTED,
                }:
                    matrix.cell(row_number, status_column, mapping.get_status_display())
                elif mapping and mapping.status == Mapping.Status.CONFIRMED:
                    matrix.cell(row_number, status_column, "Confirmado; aguardando coleta direta")
                elif len(exact_candidates) == 1:
                    candidate = exact_candidates[0]
                    matrix.cell(row_number, price_column, float(candidate.observed_price))
                    matrix.cell(
                        row_number,
                        status_column,
                        "Nome exato; busca "
                        f"{timezone.localtime(candidate.generated_at):%H:%M}; confirmar vínculo",
                    )
                    strict_exact_count += 1
                elif len(exact_candidates) > 1:
                    matrix.cell(
                        row_number, status_column, "Revisar; mais de um produto com nome exato"
                    )
                elif pair_candidates:
                    matrix.cell(row_number, status_column, "Revisar correspondência; ver sugestões")
                elif job and job.status == CollectionJob.Status.FAILED:
                    matrix.cell(
                        row_number,
                        status_column,
                        f"Consulta falhou: {job.error_code or 'erro'}",
                    )
                elif job and job.status == CollectionJob.Status.DEFERRED:
                    matrix.cell(
                        row_number,
                        status_column,
                        f"Consulta adiada: {job.error_code or 'aguardando'}",
                    )
                elif job and job.status in {
                    CollectionJob.Status.QUEUED,
                    CollectionJob.Status.LEASED,
                    CollectionJob.Status.RETRY,
                }:
                    matrix.cell(row_number, status_column, "Busca em andamento")
                else:
                    matrix.cell(row_number, status_column, "Sem resultado; não prova ausência")

        candidates_sheet = workbook.create_sheet("Sugestões")
        candidate_headers = [
            "Código ERP",
            "Produto da lista",
            "Mercado",
            "Candidato no mercado",
            "Preço observado na busca",
            "Consultado em",
            "Similaridade textual (0–100)",
            "Nome normalizado idêntico",
            "Veto de marca/tamanho/embalagem",
            "ID externo",
            "SKU",
            "GTIN",
            "Oferta por quantidade",
            "URL do produto",
        ]
        candidates_sheet.append(candidate_headers)
        for item in items:
            for retailer in retailers:
                pair_candidates = candidates_by_pair.get((item.product_id, retailer.id), [])
                ranked = sorted(
                    pair_candidates,
                    key=lambda candidate: (
                        normalize_description(candidate.name)
                        != item.product.normalized_description,
                        bool(
                            hard_match_veto(
                                {
                                    "description": item.product.description,
                                    "brand": item.product.brand,
                                },
                                {
                                    "name": candidate.name,
                                    "brand": candidate.brand,
                                    "measure": candidate.measure,
                                },
                            )
                        ),
                        -float(candidate.score),
                        candidate.id,
                    ),
                )
                for candidate in ranked[:5]:
                    vetoes = hard_match_veto(
                        {"description": item.product.description, "brand": item.product.brand},
                        {
                            "name": candidate.name,
                            "brand": candidate.brand,
                            "measure": candidate.measure,
                        },
                    )
                    bulk_offers = candidate.evidence.get("bulk_offers", [])
                    bulk_description = "; ".join(
                        f"{offer.get('minimum_quantity')} un: R$ {offer.get('price')}"
                        for offer in bulk_offers
                        if isinstance(offer, dict)
                    )
                    candidates_sheet.append(
                        [
                            item.product.erp_code,
                            item.product.description,
                            retailer.name,
                            candidate.name,
                            float(candidate.observed_price)
                            if candidate.observed_price is not None
                            else None,
                            timezone.localtime(candidate.generated_at).strftime("%d/%m %H:%M"),
                            float(candidate.score),
                            normalize_description(candidate.name)
                            == item.product.normalized_description,
                            "; ".join(vetoes),
                            candidate.external_id,
                            candidate.external_sku,
                            candidate.external_gtin,
                            bulk_description,
                            candidate.product_url,
                        ]
                    )
                    if candidate.product_url:
                        url_cell = candidates_sheet.cell(candidates_sheet.max_row, 14)
                        url_cell.hyperlink = candidate.product_url
                        url_cell.style = "Hyperlink"

        guide = workbook.create_sheet("Leia primeiro")
        guide_rows = [
            ["Lista", product_list.name],
            ["Gerada em", timezone.localtime(timezone.now()).strftime("%d/%m/%Y %H:%M %Z")],
            ["Produtos", len(items)],
            ["Mercados", len(retailers)],
            ["Combinações com candidatos", candidate_pair_count],
            ["Candidatos encontrados", candidate_count],
            [
                "Execução de descoberta",
                f"#{run.pk} — {run.get_status_display()}" if run else "Ainda não executada",
            ],
            ["Consultas concluídas", run.totals.get("concluidos", 0) if run else 0],
            [
                "Consultas adiadas ou falhas",
                f"{run.totals.get('adiados', 0)} / {run.totals.get('falhas', 0)}"
                if run
                else "0 / 0",
            ],
            [
                "Preço confirmado",
                "Vínculo confirmado e preço lido diretamente da chave do produto.",
            ],
            [
                "Nome exato",
                "Preço visto na busca pública. "
                "O vínculo ainda precisa ser confirmado pelo comprador.",
            ],
            [
                "Similaridade textual",
                "Compara os termos dos nomes. Não é probabilidade de acerto nem confirmação "
                "de que os produtos são iguais.",
            ],
            [
                "Revisar",
                "O preço fica vazio na matriz para evitar comparar produto diferente; "
                "veja a aba Sugestões.",
            ],
            [
                "Sem resultado",
                "A busca não encontrou candidato; isso não significa que o mercado não venda "
                "o produto.",
            ],
            [
                "Consulta falhou ou foi adiada",
                "A requisição não confirmou o catálogo; veja a execução antes de concluir algo.",
            ],
            ["Cobertura confirmada atualizada", fresh_price_count],
            ["Correspondências exatas pendentes", strict_exact_count],
            [
                "Fonte",
                "Preços das abas são observações públicas e podem mudar. "
                "Preços de busca não foram verificados em detalhe.",
            ],
        ]
        for row in guide_rows:
            guide.append(row)

        money_columns = {
            3 + index * 4 + offset for index in range(len(retailers)) for offset in range(3)
        }
        self._format_sheet(matrix, money_columns=money_columns)
        self._format_sheet(candidates_sheet, money_columns={5})
        self._format_sheet(guide)
        matrix.freeze_panes = "C3"
        matrix.auto_filter.ref = f"A2:{get_column_letter(matrix.max_column)}{matrix.max_row}"
        candidates_sheet.freeze_panes = "A2"
        candidates_sheet.auto_filter.ref = candidates_sheet.dimensions
        guide.column_dimensions["A"].width = 38
        guide.column_dimensions["B"].width = 100
        workbook.save(output)
        self.stdout.write(self.style.SUCCESS(f"Planilha exportada: {output}"))

    @staticmethod
    def _format_sheet(sheet, money_columns=None):
        money_columns = money_columns or set()
        header_fill = PatternFill("solid", fgColor="176B4D")
        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        for cell in sheet[2] if sheet.title == "Preços observados" else []:
            cell.fill = PatternFill("solid", fgColor="DDEFE7")
            cell.font = Font(color="153C2D", bold=True)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.row_dimensions[1].height = 30
        sheet.row_dimensions[2].height = 28
        for column in range(1, sheet.max_column + 1):
            letter = get_column_letter(column)
            if sheet.title == "Preços observados":
                width = 34 if column == 2 else 38 if column > 2 and (column - 3) % 4 == 3 else 17
            else:
                width = min(
                    max(
                        max((len(str(cell.value or "")) for cell in sheet[letter]), default=12) + 2,
                        14,
                    ),
                    56,
                )
            sheet.column_dimensions[letter].width = width
        for column in money_columns:
            for row in range(3, sheet.max_row + 1):
                sheet.cell(row, column).number_format = '"R$" #,##0.00'
        if sheet.title == "Preços observados":
            status_fills = {
                "Confirmado": PatternFill("solid", fgColor="D9EAD3"),
                "Nome exato": PatternFill("solid", fgColor="FFF2CC"),
                "Revisar": PatternFill("solid", fgColor="FCE5CD"),
                "Sem resultado": PatternFill("solid", fgColor="E7E6E6"),
            }
            for row in range(3, sheet.max_row + 1):
                for column in range(1, sheet.max_column + 1):
                    sheet.cell(row, column).alignment = Alignment(
                        vertical="center",
                        wrap_text=(column == 2 or column > 2 and (column - 3) % 4 == 3),
                    )
                for column in range(6, sheet.max_column + 1, 4):
                    value = str(sheet.cell(row, column).value or "")
                    fill = next(
                        (
                            color
                            for prefix, color in status_fills.items()
                            if value.startswith(prefix)
                        ),
                        None,
                    )
                    if fill:
                        sheet.cell(row, column).fill = fill
        sheet.sheet_view.showGridLines = False
