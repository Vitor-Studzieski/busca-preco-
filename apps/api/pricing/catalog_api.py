from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .catalog_sync import enqueue_sync
from .connectors import Candidate
from .models import CatalogItem, CellState, Retailer
from .normalization import normalize_description
from .permissions import IsAdminOrProgrammer


def search_index(retailer, term):
    from .catalog_engine import retrieve_by_queries
    from .normalization import normalize_gtin
    from .unit_search import matching_candidates

    query = normalize_description(term)
    if not query:
        return []
    gtin = normalize_gtin(term.strip())
    items = retrieve_by_queries(retailer, [query], [gtin] if gtin else [], limit=50)
    candidates = [
        Candidate(
            item.external_id,
            item.external_sku,
            item.external_gtin,
            item.name,
            item.brand,
            f"{item.measure_value}{item.measure_unit}" if item.measure_value else "",
            item.product_url,
            evidence={"source": "catalog_index", **item.evidence},
        )
        for item in items
    ]
    return matching_candidates(term, candidates)


def cell_payload(cell):
    return {
        "state": cell.state,
        "reason_code": cell.reason_code,
        "evidence": cell.evidence,
        "run": cell.run_id,
        "product": cell.product_id,
        "retailer": cell.retailer_id,
        "updated_at": cell.updated_at,
    }


def list_cells(product_list):
    product_ids = product_list.items.filter(active=True, product__active=True).values("product_id")
    cells = CellState.objects.filter(product_id__in=product_ids, retailer__active=True).order_by(
        "-run_id", "product_id", "retailer_id"
    )
    latest = {}
    for cell in cells.iterator():
        latest.setdefault((cell.product_id, cell.retailer_id), cell)
    return latest


class CatalogView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        items = CatalogItem.objects.all()
        if market := request.query_params.get("mercado"):
            items = items.filter(retailer__slug=market)
        if query := request.query_params.get("q"):
            items = items.filter(name_normalized__icontains=normalize_description(query))
        try:
            page = max(0, int(request.query_params.get("page", 0)))
        except ValueError:
            page = 0
        return Response(
            {
                "count": items.count(),
                "results": list(
                    items.order_by("pk").values(
                        "retailer_id",
                        "external_id",
                        "external_sku",
                        "external_gtin",
                        "name",
                        "brand",
                        "measure_value",
                        "measure_unit",
                        "pack_quantity",
                        "product_url",
                        "source",
                        "last_seen_at",
                    )[page * 50 : (page + 1) * 50]
                ),
            }
        )


class CatalogSyncView(APIView):
    permission_classes = [IsAdminOrProgrammer]

    @extend_schema(request=None, responses={202: OpenApiTypes.OBJECT})
    def post(self, request, mercado):
        retailer = Retailer.objects.filter(slug=mercado, active=True).first()
        if not retailer:
            raise NotFound()
        if not retailer.verified:
            raise ValidationError("Verifique o conector antes de sincronizar.")
        run = enqueue_sync(retailer)
        return Response({"id": run.pk, "status": run.status}, status=202)


class ConnectorHealthView(APIView):
    permission_classes = [IsAdminOrProgrammer]

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from .health import connector_status

        return Response(
            [
                {"mercado": retailer.slug, **connector_status(retailer)}
                for retailer in Retailer.objects.filter(active=True)
            ]
        )


def coverage_payload(product_list, state=None):
    cells = list_cells(product_list)
    if state:
        cells = {key: cell for key, cell in cells.items() if cell.state == state}
    return list(cells.values())


def current_price_cutoff():
    from datetime import timedelta

    from django.conf import settings

    return timezone.now() - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
