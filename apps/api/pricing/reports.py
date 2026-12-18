import csv
import io
from datetime import timedelta

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from rest_framework.exceptions import ValidationError

from .comparison import comparison_row
from .models import DailyReport, ListItem, PriceObservation, ProductList, Retailer


def safe(x):
    if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + x
    return x


def export_prices(product_list, fmt, params):
    if fmt not in ("xlsx", "csv"):
        raise ValidationError("Escolha XLSX ou CSV.")
    report = params.get("tipo", "geral")
    items = (
        ListItem.objects.filter(product_list=product_list, active=True, product__active=True)
        .select_related("product")
        .prefetch_related(
            "product__mappings__retailer", "product__mappings__current_price__observation"
        )
    )
    if params.get("itens"):
        ids = params["itens"].split(",")
        if not all(i.isdigit() and len(i) < 17 for i in ids):
            raise ValidationError("Itens inválidos.")
        items = items.filter(pk__in=ids)
    retailers = list(Retailer.objects.filter(active=True))
    rows = [
        [
            "ERP",
            "Produto",
            "Categoria",
            "Fornecedor",
            "Comprador",
            "Mercado",
            "Estado",
            "Unidade",
            "Preço regular",
            "Promoção",
            "Clube",
            "Pompeia − loja (R$)",
            "Diferença (%)",
            "Coleta (São Paulo)",
            "ID externo",
            "SKU",
            "Tipo de alternativa",
            "Produto alternativo",
            "Preço da alternativa",
            "Unidade da alternativa",
            "Leitura da alternativa",
            "Fonte da alternativa",
            "ID da alternativa",
            "Preço anunciado com estoque desconhecido",
            "Produto com estoque desconhecido",
            "Leitura com estoque desconhecido",
            "Equivalência",
        ]
    ]
    if report in ("historico", "semana"):
        since = timezone.now() - timedelta(days=7 if report == "semana" else 30)
        observations = (
            PriceObservation.objects.filter(
                mapping__product_id__in=items.values("product_id"),
                observed_at__gte=since,
                status=PriceObservation.Status.SUCCESS,
            )
            .select_related("mapping__product", "mapping__retailer")
            .order_by("-observed_at")
        )
        for o in observations:
            p = o.mapping.product
            rows.append(
                [
                    p.erp_code,
                    p.description,
                    p.category,
                    p.supplier,
                    p.buyer,
                    o.mapping.retailer.name,
                    o.status,
                    o.sale_unit,
                    o.regular_price,
                    o.promotional_price,
                    o.club_price,
                    None,
                    None,
                    timezone.localtime(o.observed_at).replace(tzinfo=None),
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                ]
            )
    else:
        for item in items:
            p = item.product
            row = comparison_row(item, retailers)
            for c in row["cells"]:
                o = c["current_price"]
                alternative = c.get("correlacao_auditada") or {}
                unknown_stock = c.get("oferta_estoque_desconhecido") or {}
                if c["state"] == "estoque_desconhecido" and o:
                    unknown_stock = {
                        "preco": o.regular_price,
                        "nome": o.catalog_name,
                        "consultado_em": o.observed_at.isoformat(),
                    }
                    o = None
                delta = c["difference"]
                if report == "promocoes" and not (o and (o.promotional_price or o.club_price)):
                    continue
                if report == "oportunidades" and (delta is None or delta <= 0):
                    continue
                rows.append(
                    [
                        p.erp_code,
                        p.description,
                        p.category,
                        p.supplier,
                        p.buyer,
                        c["retailer"].name,
                        c["state"],
                        o.sale_unit if o else "",
                        o.regular_price if o else None,
                        o.promotional_price if o else None,
                        o.club_price if o else None,
                        delta,
                        c["difference_percent"],
                        timezone.localtime(o.observed_at).replace(tzinfo=None) if o else None,
                        c["external_id"],
                        c["external_sku"],
                        alternative.get("tipo", ""),
                        alternative.get("nome", ""),
                        float(alternative["preco"]) if alternative.get("preco") else None,
                        alternative.get("unidade", ""),
                        alternative.get("consultado_em", ""),
                        alternative.get("url", ""),
                        alternative.get("id_externo", ""),
                        float(unknown_stock["preco"]) if unknown_stock.get("preco") else None,
                        unknown_stock.get("nome", ""),
                        unknown_stock.get("consultado_em", ""),
                        c.get("equivalence", "exato"),
                    ]
                )
    if fmt == "csv":
        output = io.StringIO()
        csv.writer(output, delimiter=";").writerows([safe(v) for v in row] for row in rows)
        response = HttpResponse(
            "\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8"
        )
    else:
        book = Workbook()
        sheet = book.active
        sheet.title = "Pompeia"
        for row in rows:
            sheet.append([safe(v) for v in row])
        for cell in sheet[1]:
            cell.fill = PatternFill("solid", fgColor="0F172A")
            cell.font = Font(color="FFFFFF", bold=True)
        for i, width in enumerate(
            [14, 46, 20, 24, 20, 30, 26, 12, 16, 16, 16, 22, 20, 25, 18, 18], 1
        ):
            sheet.column_dimensions[get_column_letter(i)].width = width
        sheet.freeze_panes = "C2"
        sheet.auto_filter.ref = sheet.dimensions
        for cells in sheet.iter_rows(min_row=2, min_col=9, max_col=13):
            for cell in cells:
                cell.number_format = '"R$" #,##0.00' if cell.column != 13 else '0.00"%"'
                if cell.column >= 12 and cell.value:
                    cell.font = Font(color="B91C1C" if cell.value > 0 else "047857")
        stream = io.BytesIO()
        book.save(stream)
        response = HttpResponse(
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    response["Content-Disposition"] = (
        f'attachment; filename="pompeia-{product_list.pk}-{timezone.localdate()}.{fmt}"'
    )
    return response


def archive_reports(day):
    for group in ProductList.objects.filter(archived=False):
        if not DailyReport.objects.filter(day=day, product_list=group).exists():
            DailyReport.objects.get_or_create(
                day=day,
                product_list=group,
                defaults={"content": export_prices(group, "xlsx", {}).content},
            )
