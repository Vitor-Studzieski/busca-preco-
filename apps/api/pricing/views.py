import csv
import hashlib
import io
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.core import signing
from django.db import connection, transaction
from django.db.models import Count, Prefetch, Q
from django.http import JsonResponse, StreamingHttpResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from openpyxl import load_workbook
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .audit import record_audit
from .comparison import (
    comparison_row,
    create_collection_run,
    create_discovery_run,
    queue_confirmed_collection,
)
from .connectors import AccessLimited, ConnectorError, get_connector
from .connectors.http import SafeHTTPClient
from .models import (
    AuditLog,
    CollectionEvent,
    CollectionJob,
    CollectionRun,
    CurrentPrice,
    ListItem,
    LoginThrottle,
    ManualPrice,
    Mapping,
    MappingCandidate,
    MasterProduct,
    PriceObservation,
    ProductEAN,
    ProductList,
    Retailer,
    RetailerNetworkState,
    User,
)
from .normalization import hard_match_veto, normalize_description, normalize_gtin
from .permissions import CanManageUsers, IsAdminOrProgrammer, IsProgrammer
from .serializers import (
    AccountCreateSerializer,
    AccountSerializer,
    AddListItemSerializer,
    AuditLogSerializer,
    BatchConfirmSerializer,
    ChangePasswordSerializer,
    CollectionEventSerializer,
    CollectionRunSerializer,
    ImportPreviewSerializer,
    ListImportConfirmSerializer,
    ListItemSerializer,
    LoginSerializer,
    ManualPriceSerializer,
    MappingCandidateSerializer,
    MappingConfirmSerializer,
    MappingSerializer,
    MasterProductSerializer,
    PasswordResetSerializer,
    PasteUrlSerializer,
    ProductListSerializer,
    RetailerSerializer,
    SearchSerializer,
)
from .unit_search import matching_candidates, search_terms, without_size

OPENAPI_JSON_OBJECT = {"type": "object", "additionalProperties": True}


def _account_payload(user):
    return AccountSerializer(user).data


def _record(request, action_name, instance, before=None, after=None):
    record_audit(
        request.user,
        action_name,
        instance,
        before=before,
        after=after,
        request_id=request.headers.get("X-Request-ID", ""),
    )


@extend_schema(responses={200: {"type": "object", "properties": {"csrfToken": {"type": "string"}}}})
@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf_token(request):
    return Response({"csrfToken": get_token(request)})


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(request=LoginSerializer, responses={200: AccountSerializer})
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        password = serializer.validated_data["password"]
        remember = serializer.validated_data["remember"]
        digest = LoginThrottle.digest(email)
        now = timezone.now()
        with transaction.atomic():
            throttle, _ = LoginThrottle.objects.select_for_update().get_or_create(
                email_digest=digest
            )
            if throttle.is_locked:
                response = Response(
                    {
                        "error": {
                            "code": "login_locked",
                            "message": "Aguarde antes de tentar novamente.",
                            "details": {},
                        }
                    },
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
                response["Retry-After"] = str(
                    max(1, int((throttle.locked_until - now).total_seconds()))
                )
                return response
            user = authenticate(request, email=email, password=password)
            if user is None or not user.is_active:
                throttle.failed_count += 1
                if throttle.failed_count >= 5:
                    throttle.lock_level = min(throttle.lock_level + 1, 7)
                    delay_seconds = min(60 * (2 ** (throttle.lock_level - 1)), 3600)
                    throttle.locked_until = now + timedelta(seconds=delay_seconds)
                    throttle.failed_count = 0
                throttle.save()
                return Response(
                    {
                        "error": {
                            "code": "invalid_credentials",
                            "message": "E-mail ou senha inválidos.",
                            "details": {},
                        }
                    },
                    status=status.HTTP_401_UNAUTHORIZED,
                )
            throttle.failed_count = 0
            throttle.locked_until = None
            throttle.lock_level = 0
            throttle.save()
            login(request, user)
            request.session.set_expiry(30 * 24 * 60 * 60 if remember else 0)
        response = Response({"user": _account_payload(user), "csrfToken": get_token(request)})
        response.set_cookie(
            "sessionid",
            request.session.session_key,
            max_age=30 * 24 * 60 * 60 if remember else None,
            httponly=True,
            secure=not settings.DEBUG,
            samesite="Lax",
        )
        return response


class LogoutView(APIView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AuthMeView(APIView):
    @extend_schema(responses={200: OPENAPI_JSON_OBJECT})
    def get(self, request):
        return Response({"user": _account_payload(request.user)})


class ChangePasswordView(APIView):
    @extend_schema(request=ChangePasswordSerializer, responses={200: OPENAPI_JSON_OBJECT})
    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        update_session_auth_hash(request, request.user)
        _record(request, "usuario.senha_alterada", request.user)
        return Response({"status": "senha_alterada"})


class AccountViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all().order_by("display_name")
    permission_classes = [CanManageUsers]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["email", "display_name"]
    ordering_fields = ["display_name", "email", "role", "last_login"]

    def get_serializer_class(self):
        if self.action == "create":
            return AccountCreateSerializer
        if self.action in {"update", "partial_update"}:
            return AccountSerializer
        return AccountSerializer

    def perform_create(self, serializer):
        if (
            self.request.user.role == User.Role.ADMIN
            and serializer.validated_data.get("role") == User.Role.PROGRAMMER
        ):
            raise PermissionDenied("Somente um programador pode criar outro programador.")
        user = serializer.save()
        _record(
            self.request, "usuario.criado", user, after={"email": user.email, "role": user.role}
        )

    def perform_update(self, serializer):
        if (
            self.request.user.role == User.Role.ADMIN
            and serializer.validated_data.get("role", serializer.instance.role)
            == User.Role.PROGRAMMER
        ):
            raise PermissionDenied("Somente um programador pode alterar esse papel.")
        user = serializer.save()
        _record(
            self.request,
            "usuario.atualizado",
            user,
            after={"role": user.role, "is_active": user.is_active},
        )

    def perform_destroy(self, instance):
        before = {"is_active": instance.is_active}
        instance.is_active = False
        instance.save(update_fields=["is_active"])
        _record(
            self.request, "usuario.desativado", instance, before=before, after={"is_active": False}
        )

    @action(detail=True, methods=["post"], url_path="redefinir-senha")
    def reset_password(self, request, pk=None):
        user = self.get_object()
        serializer = PasswordResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user.set_password(serializer.validated_data["password"])
        user.save(update_fields=["password"])
        _record(request, "usuario.senha_redefinida", user)
        return Response({"status": "senha_redefinida"})


class RetailerViewSet(viewsets.ModelViewSet):
    queryset = Retailer.objects.all()
    serializer_class = RetailerSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "network", "unit", "slug"]
    ordering_fields = ["order", "name"]

    def get_permissions(self):
        if self.request.method in {"GET", "HEAD", "OPTIONS"}:
            return [IsAuthenticated()]
        return [IsProgrammer()]

    def perform_update(self, serializer):
        before = RetailerSerializer(serializer.instance).data
        retailer = serializer.save()
        _record(
            self.request,
            "mercado.atualizado",
            retailer,
            before=before,
            after=RetailerSerializer(retailer).data,
        )


class MasterProductViewSet(viewsets.ModelViewSet):
    queryset = MasterProduct.objects.prefetch_related("eans", "mappings__retailer").all()
    serializer_class = MasterProductSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["erp_code", "description", "normalized_description", "brand"]
    ordering_fields = ["erp_code", "description", "created_at"]

    def get_queryset(self):
        queryset = super().get_queryset()
        active = self.request.query_params.get("active")
        if active in {"true", "false"}:
            queryset = queryset.filter(active=(active == "true"))
        return queryset

    def perform_create(self, serializer):
        product = serializer.save(created_by=self.request.user)
        _record(self.request, "produto.criado", product, after={"erp_code": product.erp_code})
        for retailer in Retailer.objects.filter(active=True):
            Mapping.objects.get_or_create(
                product=product,
                retailer=retailer,
                defaults={"status": Mapping.Status.UNRESOLVED},
            )

    def perform_update(self, serializer):
        before = {
            "description": serializer.instance.description,
            "active": serializer.instance.active,
        }
        product = serializer.save()
        _record(
            self.request,
            "produto.atualizado",
            product,
            before=before,
            after={"description": product.description, "active": product.active},
        )

    def perform_destroy(self, instance):
        instance.active = False
        instance.save(update_fields=["active"])
        _record(self.request, "produto.desativado", instance, after={"active": False})

    @action(detail=True, methods=["post"], url_path="eans")
    def add_ean(self, request, pk=None):
        product = self.get_object()
        gtin = normalize_gtin(request.data.get("gtin", ""))
        if not gtin:
            raise ValidationError({"gtin": "Informe um GTIN válido."})
        ean, created = ProductEAN.objects.get_or_create(
            gtin14=gtin,
            defaults={"product": product, "primary": not product.eans.exists()},
        )
        if not created and ean.product_id != product.pk:
            raise ValidationError({"gtin": "Este GTIN já pertence a outro produto."})
        _record(request, "produto.gtin_adicionado", product, after={"gtin14": gtin})
        return Response(
            {"id": ean.pk, "gtin14": ean.gtin14}, status=status.HTTP_201_CREATED if created else 200
        )


class ProductListViewSet(viewsets.ModelViewSet):
    queryset = ProductList.objects.annotate(
        active_item_count=Count("items", filter=Q(items__active=True), distinct=True)
    ).prefetch_related("retailers")
    serializer_class = ProductListSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "created_at", "updated_at", "last_collection_at"]

    @action(detail=True, methods=["get"], url_path="cobertura")
    def coverage(self, request, pk=None):
        from .catalog_api import coverage_payload

        cells = coverage_payload(self.get_object())
        return Response(
            {
                "total": len(cells),
                "estados": dict(Counter(cell.state for cell in cells)),
            }
        )

    @action(detail=True, methods=["get"], url_path="celulas")
    def cells(self, request, pk=None):
        from .catalog_api import cell_payload, coverage_payload

        cells = coverage_payload(self.get_object(), request.query_params.get("estado"))
        return Response([cell_payload(cell) for cell in cells])

    def get_throttles(self):
        if getattr(self, "action", None) in {"update_prices", "map_products"}:
            self.throttle_scope = "collection_trigger"
        return super().get_throttles()

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.query_params.get("archived") != "true":
            queryset = queryset.filter(archived=False)
        return queryset

    def perform_create(self, serializer):
        product_list = serializer.save(created_by=self.request.user, updated_by=self.request.user)
        _record(self.request, "lista.criada", product_list, after={"name": product_list.name})

    def perform_update(self, serializer):
        before = {"name": serializer.instance.name, "archived": serializer.instance.archived}
        product_list = serializer.save(updated_by=self.request.user)
        _record(
            self.request,
            "lista.atualizada",
            product_list,
            before=before,
            after={"name": product_list.name, "archived": product_list.archived},
        )

    def perform_destroy(self, instance):
        instance.archived = True
        instance.updated_by = self.request.user
        instance.save(update_fields=["archived", "updated_by", "updated_at"])
        _record(self.request, "lista.arquivada", instance, after={"archived": True})

    @action(detail=True, methods=["get"], url_path="comparacao")
    def comparison(self, request, pk=None):
        product_list = self.get_object()
        from .catalog_api import list_cells

        terminal_cells = list_cells(product_list)
        retailers = list(Retailer.objects.filter(active=True).order_by("order", "name"))
        items = list(
            ListItem.objects.filter(product_list=product_list, active=True, product__active=True)
            .select_related("product")
            .prefetch_related(
                "product__eans",
                "product__mappings__retailer",
                "product__mappings__current_price__observation",
            )
            .order_by("position", "id")
        )
        candidate_cutoff = timezone.now() - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
        candidates_by_pair = {}
        recent = MappingCandidate.objects.filter(
            product_id__in=[item.product_id for item in items],
            retailer_id__in=[retailer.id for retailer in retailers],
            dismissed=False,
            generated_at__gte=candidate_cutoff,
        )
        counts = {
            (r["product_id"], r["retailer_id"]): r["n"]
            for r in recent.order_by().values("product_id", "retailer_id").annotate(n=Count("id"))
        }
        # Keep discovery counts, but only inspect strong leads for provisional display.
        candidates = (
            recent.filter(
                Q(score__gte=90) | Q(external_gtin__in=ProductEAN.objects.values("gtin14")),
                observed_price__gt=0,
                retailer_id__in=[retailer.id for retailer in retailers],
                dismissed=False,
                generated_at__gte=candidate_cutoff,
            )
            .only(
                "id",
                "product_id",
                "retailer_id",
                "dismissed",
                "external_id",
                "external_sku",
                "external_gtin",
                "product_url",
                "name",
                "brand",
                "measure",
                "observed_price",
                "generated_at",
                "score",
            )
            .order_by("-score", "id")
        )
        for candidate in candidates:
            candidates_by_pair.setdefault((candidate.product_id, candidate.retailer_id), []).append(
                candidate
            )
        owners = dict(ProductEAN.objects.values_list("gtin14", "product_id"))
        for item in items:
            for mapping in item.product.mappings.all():
                mapping._gtin_owners = owners
                mapping._trusted_names = [
                    m.catalog_name
                    for m in item.product.mappings.all()
                    if m.pk != mapping.pk
                    and m.status == Mapping.Status.CONFIRMED
                    and m.method in (Mapping.Method.MANUAL, Mapping.Method.GTIN, Mapping.Method.URL)
                ]
        rows = [
            comparison_row(item, retailers, candidates_by_pair=candidates_by_pair) for item in items
        ]
        serialized_shops = {shop.pk: RetailerSerializer(shop).data for shop in retailers}
        levels = list(Mapping.Equivalence.values)
        level = request.query_params.get("equivalencia", "todos")
        if level not in ["todos", *levels]:
            raise ValidationError({"equivalencia": "Nível inválido."})
        for row in rows:
            for cell in row["cells"]:
                if level != "todos" and cell.get("equivalence", "exato") != level:
                    cell.update(
                        current_price=None,
                        difference=None,
                        difference_percent=None,
                        state="equivalencia_filtrada",
                    )
                count = counts.get((row["product"].pk, cell["retailer"].pk), 0)
                terminal = terminal_cells.get((row["product"].pk, cell["retailer"].pk))
                if terminal:
                    cell["terminal_state"] = terminal.state
                    cell["terminal_reason"] = terminal.reason_code
                    cell["terminal_evidence"] = terminal.evidence
                cell["candidate_count"] = count
                if count and cell["state"] == "pendente_mapeamento":
                    cell["state"] = "revisar_mapeamento"
                    if row["state"] == "pendente_mapeamento":
                        row["state"] = "revisar_mapeamento"
        from .dashboard import collection_summary, dashboard_summary

        return Response(
            {
                "list_id": product_list.pk,
                "dashboard": {
                    **dashboard_summary(rows, retailers),
                    "collection": collection_summary(product_list),
                },
                "retailers": RetailerSerializer(retailers, many=True).data,
                "count": len(rows),
                "results": [
                    {
                        "item_id": row["item_id"],
                        "product": MasterProductSerializer(row["product"]).data,
                        "state": row["state"],
                        "reference": _serialize_cell(row["reference"], serialized_shops),
                        "cells": [_serialize_cell(cell, serialized_shops) for cell in row["cells"]],
                    }
                    for row in rows
                ],
            }
        )

    @action(detail=True, methods=["get", "post"], url_path="itens")
    def items(self, request, pk=None):
        product_list = self.get_object()
        if request.method == "GET":
            items = (
                product_list.items.filter(active=True)
                .select_related("product")
                .prefetch_related("product__eans", "product__mappings__retailer")
            )
            return Response(ListItemSerializer(items, many=True).data)
        serializer = AddListItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = serializer.validated_data["product"]
        item, created = ListItem.objects.get_or_create(
            product_list=product_list,
            product=product,
            defaults={
                "position": product_list.items.filter(active=True).count(),
                "note": serializer.validated_data["note"],
                "added_by": request.user,
            },
        )
        for retailer in Retailer.objects.filter(active=True):
            Mapping.objects.get_or_create(
                product=product,
                retailer=retailer,
                defaults={"status": Mapping.Status.UNRESOLVED},
            )
        if created:
            create_discovery_run(
                product_list=product_list,
                user=request.user,
                product_ids=[product.pk],
            )
        _record(request, "lista.item_adicionado", item, after={"product_id": product.pk})
        return Response(
            ListItemSerializer(item).data, status=status.HTTP_201_CREATED if created else 200
        )

    @action(detail=True, methods=["post"], url_path="atualizar")
    def update_prices(self, request, pk=None):
        self.throttle_scope = "collection_trigger"
        product_list = self.get_object()
        run = create_collection_run(
            product_list=product_list,
            kind=CollectionRun.Kind.LIST,
            user=request.user,
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
        _record(request, "lista.coleta_solicitada", product_list, after={"run_id": run.pk})
        return Response(CollectionRunSerializer(run).data, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["post"], url_path="mapear")
    def map_products(self, request, pk=None):
        product_list = self.get_object()
        run = create_discovery_run(product_list=product_list, user=request.user)
        _record(request, "lista.mapeamento_solicitado", product_list, after={"run_id": run.pk})
        return Response(CollectionRunSerializer(run).data, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["get"], url_path="exportar")
    def export(self, request, pk=None):
        product_list = self.get_object()
        format_name = request.query_params.get("formato", "csv").lower()
        from .reports import export_prices

        return export_prices(product_list, format_name, request.query_params)


def _serialize_cell(cell, serialized_shops=None):
    if cell is None:
        return None
    observation = cell["current_price"]
    candidate = cell["search_candidate"]
    return {
        "retailer": serialized_shops[cell["retailer"].pk]
        if serialized_shops
        else RetailerSerializer(cell["retailer"]).data,
        "mapping_status": cell["mapping_status"],
        "equivalence": cell.get("equivalence", "exato"),
        "correlacao_llama": cell.get("correlacao_llama"),
        "correlacao_auditada": cell.get("correlacao_auditada"),
        "oferta_estoque_desconhecido": cell.get("oferta_estoque_desconhecido"),
        "external_id": cell["external_id"],
        "external_sku": cell["external_sku"],
        "current_price": {
            "id": observation.pk,
            "observed_at": observation.observed_at,
            "regular_price": observation.regular_price,
            "promotional_price": observation.promotional_price,
            "club_price": observation.club_price,
            "quantity_offer": observation.quantity_offer,
            "sale_unit": observation.sale_unit,
            "price_per_measure": observation.price_per_measure,
            "availability": observation.availability,
            "catalog_name": observation.catalog_name,
            "product_url": observation.product_url,
            "status": observation.status,
        }
        if observation
        else None,
        "search_candidate": {
            "id": candidate.pk,
            "name": candidate.name,
            "observed_price": candidate.observed_price,
            "observed_at": candidate.generated_at,
            "product_url": candidate.product_url,
            "external_id": candidate.external_id,
            "external_sku": candidate.external_sku,
        }
        if candidate
        else None,
        "candidate_count": cell["candidate_count"],
        "terminal_state": cell.get("terminal_state"),
        "terminal_reason": cell.get("terminal_reason"),
        "terminal_evidence": cell.get("terminal_evidence", {}),
        "state": cell["state"],
        "difference": cell["difference"],
        "difference_percent": cell["difference_percent"],
    }


def _safe_cell(value):
    text = str(value) if value is not None else ""
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


class ListItemDetailView(APIView):
    @extend_schema(responses={204: None})
    def delete(self, request, list_id, item_id):
        try:
            item = ListItem.objects.get(pk=item_id, product_list_id=list_id, active=True)
        except ListItem.DoesNotExist as error:
            raise NotFound("Item da lista não encontrado.") from error
        item.active = False
        item.removed_at = timezone.now()
        item.save(update_fields=["active", "removed_at"])
        _record(request, "lista.item_removido", item, after={"active": False})
        return Response(status=status.HTTP_204_NO_CONTENT)


class MappingViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Mapping.objects.select_related(
        "product", "retailer", "confirmed_by"
    ).prefetch_related(
        Prefetch("manual_prices", queryset=ManualPrice.objects.select_related("author")),
        "product__eans",
        Prefetch(
            "product__candidates",
            queryset=MappingCandidate.objects.filter(dismissed=False),
            to_attr="active_candidates",
        ),
    )
    serializer_class = MappingSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        status_filter = self.request.query_params.get("status")
        retailer = self.request.query_params.get("mercado")
        list_id = self.request.query_params.get("lista")
        pending_only = self.request.query_params.get("pendencias") == "true"
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if pending_only:
            queryset = queryset.filter(
                status__in=[
                    Mapping.Status.UNRESOLVED,
                    Mapping.Status.CANDIDATE,
                    Mapping.Status.DIVERGENT,
                    Mapping.Status.REJECTED,
                ]
            )
        if retailer:
            queryset = queryset.filter(retailer__slug=retailer)
        if list_id:
            queryset = queryset.filter(
                product__list_items__product_list_id=list_id, product__list_items__active=True
            )
        if self.request.query_params.get("search"):
            query = normalize_description(self.request.query_params["search"])
            queryset = queryset.filter(
                Q(product__normalized_description__icontains=query)
                | Q(product__erp_code__icontains=self.request.query_params["search"])
            )
        return queryset.distinct()

    @action(detail=True, methods=["get"], url_path="candidatos")
    def candidates(self, request, pk=None):
        mapping = self.get_object()
        candidates = list(
            mapping.product.candidates.filter(retailer=mapping.retailer, dismissed=False)
        )
        candidates.sort(
            key=lambda candidate: (
                bool((candidate.evidence or {}).get("llm_suggestion")),
                candidate.score,
                candidate.generated_at,
            ),
            reverse=True,
        )
        return Response(
            MappingCandidateSerializer(
                candidates,
                many=True,
                context={**self.get_serializer_context(), "master_product": mapping.product},
            ).data
        )

    @action(detail=True, methods=["post"], url_path="confirmar")
    def confirm(self, request, pk=None):
        mapping = self.get_object()
        serializer = MappingConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        candidate = None
        if values.get("candidate_id"):
            candidate = MappingCandidate.objects.filter(
                pk=values["candidate_id"],
                product=mapping.product,
                retailer=mapping.retailer,
                dismissed=False,
            ).first()
            if candidate is None:
                raise ValidationError(
                    {"candidate_id": "O candidato não pertence a este produto e mercado."}
                )
            candidate_gtin = normalize_gtin(candidate.external_gtin)
            values.update(
                external_id=candidate.external_id,
                external_sku=candidate.external_sku,
                external_gtin=candidate_gtin,
                product_url=candidate.product_url,
                catalog_name=candidate.name,
                catalog_brand=candidate.brand,
                catalog_measure=candidate.measure,
            )
        if not any(values.get(field) for field in ("external_id", "external_sku", "product_url")):
            raise ValidationError("O candidato não contém uma chave direta.")
        if values.get("product_url"):
            _validate_manual_product_url(mapping.retailer, values["product_url"])
        before = MappingSerializer(mapping).data
        mapping.external_id = values.get("external_id", "")
        mapping.external_sku = values.get("external_sku", "")
        mapping.external_gtin = normalize_gtin(values.get("external_gtin", "")) or ""
        mapping.product_url = values.get("product_url", "")
        mapping.catalog_name = values.get("catalog_name", "")
        mapping.catalog_brand = values.get("catalog_brand", "")
        mapping.catalog_measure = values.get("catalog_measure", "")
        mapping.equivalence = values.get("equivalence", Mapping.Equivalence.EXACT)
        mapping.method = Mapping.Method.MANUAL
        mapping.status = Mapping.Status.CONFIRMED
        mapping.confirmed_by = request.user
        mapping.confirmed_at = timezone.now()
        mapping.last_validated_at = timezone.now()
        mapping.evidence = {
            "reviewed_by_user": True,
            "candidate_id": candidate.pk if candidate else None,
            "candidate_evidence": candidate.evidence if candidate else {},
            "connector_verified": mapping.retailer.verified,
        }
        mapping.full_clean()
        mapping.save()
        CurrentPrice.objects.filter(mapping=mapping).delete()
        queue_confirmed_collection(mapping, user=request.user)
        from .review import record_label

        record_label(mapping, label="igual", user=request.user, candidate=candidate)
        _record(
            request,
            "mapeamento.confirmado",
            mapping,
            before=before,
            after=MappingSerializer(mapping).data,
        )
        return Response(MappingSerializer(mapping).data)

    @extend_schema(request=ManualPriceSerializer, responses={201: ManualPriceSerializer})
    @action(detail=True, methods=["post"], url_path="preco-manual")
    @transaction.atomic
    def manual_price(self, request, pk=None):
        mapping = self.get_object()
        data = ManualPriceSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        url = data.validated_data.get("product_url", "")
        if url:
            _validate_manual_product_url(mapping.retailer, url)
        manual = data.save(author=request.user, mapping=mapping)
        PriceObservation.objects.create(
            mapping=mapping,
            source="manual",
            author=request.user,
            regular_price=manual.price,
            observed_at=manual.observed_at,
            product_url=manual.product_url,
            label_photo_url=data.validated_data.get("label_photo_url", ""),
            catalog_name=mapping.product.description[:300],
            status=PriceObservation.Status.SUCCESS,
        )
        _record(request, "mapeamento.preco_manual", mapping, after=dict(data.data))
        return Response(data.data, status=201)

    @action(detail=True, methods=["post"], url_path="nenhum-destes")
    @transaction.atomic
    def reject_group(self, request, pk=None):
        from .review import record_label

        mapping = self.get_object()
        ids = request.data.get("candidate_ids")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 3
            or not all(type(i) is int for i in ids)
        ):
            raise ValidationError("Selecione de um a três candidatos.")
        candidates = list(
            MappingCandidate.objects.select_for_update().filter(
                pk__in=ids, product=mapping.product, retailer=mapping.retailer, dismissed=False
            )
        )
        if len(candidates) != len(ids) or mapping.status == Mapping.Status.CONFIRMED:
            raise ValidationError("Atualize as sugestões deste produto e mercado.")
        for candidate in candidates:
            record_label(mapping, label="diferente", user=request.user, candidate=candidate)
        MappingCandidate.objects.filter(pk__in=ids).update(dismissed=True)
        if not MappingCandidate.objects.filter(
            product=mapping.product, retailer=mapping.retailer, dismissed=False
        ).exists():
            Mapping.objects.filter(pk=mapping.pk, status=Mapping.Status.CANDIDATE).update(
                status=Mapping.Status.UNRESOLVED
            )
        _record(request, "mapeamento.grupo_rejeitado", mapping, after={"candidate_ids": ids})
        return Response({"rejeitados": ids})

    @action(detail=True, methods=["post"], url_path="rejeitar")
    def reject(self, request, pk=None):
        mapping = self.get_object()
        if mapping.status == Mapping.Status.CONFIRMED:
            raise ValidationError("Um vínculo confirmado exige revisão explícita.")
        candidate_id = request.data.get("candidate_id")
        candidate = MappingCandidate.objects.filter(
            pk=candidate_id, product=mapping.product, retailer=mapping.retailer
        ).first()
        if candidate is None:
            raise ValidationError({"candidate_id": "Informe um candidato válido."})
        candidate.dismissed = True
        candidate.save(update_fields=["dismissed"])
        from .review import record_label

        record_label(mapping, label="diferente", user=request.user, candidate=candidate)
        if not mapping.product.candidates.filter(
            retailer=mapping.retailer, dismissed=False
        ).exists():
            mapping.status = Mapping.Status.UNRESOLVED
            mapping.save(update_fields=["status", "updated_at"])
        _record(
            request, "mapeamento.candidato_rejeitado", mapping, after={"candidate_id": candidate.pk}
        )
        return Response({"status": "rejeitado", "candidate_id": candidate.pk})

    @action(detail=True, methods=["post"], url_path="nao-vendido")
    def not_sold(self, request, pk=None):
        mapping = self.get_object()
        before = MappingSerializer(mapping).data
        CurrentPrice.objects.filter(mapping=mapping).delete()
        mapping.status = Mapping.Status.NOT_SOLD
        mapping.external_id = ""
        mapping.external_sku = ""
        mapping.external_gtin = ""
        mapping.product_url = ""
        mapping.catalog_name = ""
        mapping.confirmed_by = request.user
        mapping.confirmed_at = timezone.now()
        mapping.evidence = {"reviewed_by_user": True, "not_sold": True}
        mapping.save()
        from .review import record_label

        record_label(mapping, label="ausente", user=request.user)
        _record(
            request,
            "mapeamento.nao_vendido",
            mapping,
            before=before,
            after=MappingSerializer(mapping).data,
        )
        return Response(MappingSerializer(mapping).data)

    @action(detail=True, methods=["post"], url_path="desfazer")
    def undo(self, request, pk=None):
        mapping = self.get_object()
        allowed = request.user.role in {User.Role.ADMIN, User.Role.PROGRAMMER} or (
            mapping.confirmed_by_id == request.user.pk
        )
        if not allowed:
            raise PermissionDenied("Somente quem confirmou ou um administrador pode desfazer.")
        before = MappingSerializer(mapping).data
        CurrentPrice.objects.filter(mapping=mapping).delete()
        mapping.status = (
            Mapping.Status.CANDIDATE
            if mapping.product.candidates.filter(
                retailer=mapping.retailer, dismissed=False
            ).exists()
            else Mapping.Status.UNRESOLVED
        )
        mapping.external_id = ""
        mapping.external_sku = ""
        mapping.external_gtin = ""
        mapping.product_url = ""
        mapping.catalog_name = ""
        mapping.catalog_brand = ""
        mapping.catalog_measure = ""
        mapping.method = ""
        mapping.confirmed_by = None
        mapping.confirmed_at = None
        mapping.evidence = {}
        mapping.save()
        _record(
            request,
            "mapeamento.desfeito",
            mapping,
            before=before,
            after=MappingSerializer(mapping).data,
        )
        return Response(MappingSerializer(mapping).data)

    @action(detail=False, methods=["post"], url_path="colar-url")
    def paste_url(self, request):
        data = PasteUrlSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        product = data.validated_data["product_id"]
        retailer = data.validated_data["retailer_id"]
        url = data.validated_data["url"]
        _validate_manual_product_url(retailer, url)
        if not retailer.verified:
            raise ValidationError(
                {"retailer": "O conector deste mercado ainda não está liberado para leitura."}
            )
        connector = get_connector(retailer.connector_key)
        read_product = getattr(connector, "candidate_from_url", None)
        if read_product is None:
            raise ValidationError(
                {"retailer": "A leitura de URL ainda não foi validada para este mercado."}
            )
        try:
            candidate_data = read_product(retailer, url)
        except AccessLimited as error:
            _pause_retailer(retailer, error)
            raise ValidationError(
                {"url": "O mercado limitou o acesso; a rede foi pausada."}
            ) from error
        except ConnectorError as error:
            raise ValidationError({"url": str(error)}) from error
        mapping, _ = Mapping.objects.get_or_create(
            product=product,
            retailer=retailer,
            defaults={"status": Mapping.Status.UNRESOLVED},
        )
        candidate, _ = MappingCandidate.objects.update_or_create(
            product=product,
            retailer=retailer,
            external_id=candidate_data.external_id,
            product_url=candidate_data.product_url,
            defaults={
                "external_sku": candidate_data.external_sku,
                "external_gtin": candidate_data.external_gtin,
                "name": candidate_data.name[:300],
                "brand": candidate_data.brand[:160],
                "measure": candidate_data.measure[:100],
                "score": 100,
                "reasons": ["URL lida; confira o produto e a unidade antes de confirmar."],
                "vetoes": hard_match_veto(
                    {"description": product.description, "brand": product.brand},
                    {
                        "name": candidate_data.name,
                        "brand": candidate_data.brand,
                        "measure": candidate_data.measure,
                    },
                ),
                "observed_price": candidate_data.observed_price,
                "evidence": candidate_data.evidence,
                "generated_at": timezone.now(),
                "dismissed": False,
            },
        )
        mapping.status = Mapping.Status.CANDIDATE
        mapping.save(update_fields=["status", "updated_at"])
        _record(request, "mapeamento.url_colada", mapping, after={"candidate_id": candidate.pk})
        return Response(MappingCandidateSerializer(candidate).data, status=status.HTTP_202_ACCEPTED)

    @action(detail=False, methods=["post"], url_path="confirmar-em-lote/previa")
    def batch_preview(self, request):
        ids = request.data.get("candidate_ids", [])
        if not isinstance(ids, list) or not ids or len(ids) > 250:
            raise ValidationError({"candidate_ids": "Informe de 1 a 250 candidatos."})
        candidates = list(
            MappingCandidate.objects.select_related("product", "retailer").filter(
                pk__in=ids, dismissed=False
            )
        )
        if len(candidates) != len(set(ids)):
            raise ValidationError("Alguns candidatos não existem ou estão descartados.")
        pairs = {(c.product_id, c.retailer_id) for c in candidates}
        if (
            len(pairs) != len(candidates)
            or Mapping.objects.filter(
                status=Mapping.Status.CONFIRMED,
                product_id__in=[c.product_id for c in candidates],
                retailer_id__in=[c.retailer_id for c in candidates],
            ).exists()
        ):
            raise ValidationError("O lote contém vínculos já confirmados ou produtos repetidos.")
        rows = []
        for candidate in candidates:
            vetoes = [
                issue
                for issue in hard_match_veto(
                    {
                        "description": candidate.product.description,
                        "brand": candidate.product.brand,
                    },
                    {
                        "name": candidate.name,
                        "brand": candidate.brand,
                        "measure": candidate.measure,
                    },
                )
                if "medida" in issue or "embalagem" in issue
            ]
            rows.append(
                {
                    "candidate_id": candidate.pk,
                    "product": candidate.product.description,
                    "retailer": candidate.retailer.name,
                    "candidate": candidate.name,
                    "vetoes": vetoes,
                }
            )
        token = signing.dumps(
            {"candidate_ids": sorted(ids), "created": timezone.now().isoformat()},
            salt="mapping-batch-preview",
            compress=True,
        )
        return Response({"preview_token": token, "count": len(rows), "results": rows})

    @action(detail=False, methods=["post"], url_path="confirmar-em-lote")
    def batch_confirm(self, request):
        serializer = BatchConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ids = sorted(serializer.validated_data["candidate_ids"])
        try:
            preview = signing.loads(
                serializer.validated_data["preview_token"],
                salt="mapping-batch-preview",
                max_age=300,
            )
        except signing.BadSignature as error:
            raise ValidationError({"preview_token": "A prévia expirou; gere uma nova."}) from error
        if preview.get("candidate_ids") != ids:
            raise ValidationError(
                {"preview_token": "A lista de candidatos não corresponde à prévia."}
            )
        candidates = list(
            MappingCandidate.objects.select_related("product", "retailer").filter(
                pk__in=ids, dismissed=False
            )
        )
        if len(candidates) != len(ids):
            raise ValidationError("Um candidato mudou depois da prévia. Gere uma nova.")
        confirmed = []
        with transaction.atomic():
            for candidate in candidates:
                mapping, _ = Mapping.objects.get_or_create(
                    product=candidate.product,
                    retailer=candidate.retailer,
                    defaults={"status": Mapping.Status.UNRESOLVED},
                )
                mapping = Mapping.objects.select_for_update().get(pk=mapping.pk)
                if mapping.status == Mapping.Status.CONFIRMED:
                    raise ValidationError("Um vínculo já foi confirmado. Gere uma nova prévia.")
                if candidate.vetoes or any(
                    "medida" in issue or "embalagem" in issue
                    for issue in hard_match_veto(
                        {
                            "description": candidate.product.description,
                            "brand": candidate.product.brand,
                        },
                        {
                            "name": candidate.name,
                            "brand": candidate.brand,
                            "measure": candidate.measure,
                        },
                    )
                ):
                    raise ValidationError(
                        "O lote contém um candidato com conflito de apresentação."
                    )
                _confirm_candidate(mapping, candidate, request.user)
                _record(
                    request,
                    "mapeamento.confirmado_lote",
                    mapping,
                    after={"candidate_id": candidate.pk},
                )
                confirmed.append(mapping.pk)
        return Response({"confirmed": len(confirmed), "mapping_ids": confirmed})


def _confirm_candidate(mapping, candidate, user):
    mapping.external_id = candidate.external_id
    mapping.external_sku = candidate.external_sku
    mapping.external_gtin = normalize_gtin(candidate.external_gtin) or ""
    mapping.product_url = candidate.product_url
    mapping.catalog_name = candidate.name
    mapping.catalog_brand = candidate.brand
    mapping.catalog_measure = candidate.measure
    mapping.method = Mapping.Method.MANUAL
    mapping.status = Mapping.Status.CONFIRMED
    mapping.confirmed_by = user
    mapping.confirmed_at = timezone.now()
    mapping.last_validated_at = timezone.now()
    mapping.evidence = {
        "reviewed_by_user": True,
        "candidate_id": candidate.pk,
        "candidate_evidence": candidate.evidence,
    }
    mapping.full_clean()
    mapping.save()
    CurrentPrice.objects.filter(mapping=mapping).delete()
    queue_confirmed_collection(mapping, user=user)
    from .review import record_label

    record_label(mapping, label="igual", user=user, candidate=candidate)


def _validate_manual_product_url(retailer, url):
    connector = get_connector(retailer.connector_key)
    client = SafeHTTPClient(connector.allowed_hosts)
    try:
        client.validate_url(url)
    except (ConnectorError, ValueError) as error:
        raise ValidationError({"url": "URL pública inválida para o mercado."}) from error
    expected_host = (retailer.base_url.split("/")[2] or "").lower()
    if retailer.connector_key == "tauste":
        if not re.fullmatch(r"/marilia/[^?#]+\.html", urlsplit(url).path):
            raise ValidationError({"url": "Informe o link do produto do Tauste Marília."})
        return
    if retailer.connector_key == "confianca" and not connector.product_path.fullmatch(
        urlsplit(url).path
    ):
        raise ValidationError({"url": "Informe uma página de produto do Confiança Marília."})
    if (url.split("/")[2] or "").lower() != expected_host:
        raise ValidationError({"url": "O link pertence a outro domínio."})
    if retailer.connector_key == "lider":
        expected_path = (
            str(retailer.public_config.get("store_path", "")).rstrip("/") + "/produto/m/"
        )
        if not urlsplit(url).path.startswith(expected_path):
            raise ValidationError({"url": "O link não pertence à unidade selecionada."})
    if retailer.connector_key == "atacadao" and not connector.product_path.fullmatch(
        urlsplit(url).path
    ):
        raise ValidationError({"url": "Informe uma página de produto do Atacadão."})
    if retailer.connector_key == "pompeia":
        from .connectors.retailers import POMPEIA_PRODUCT_PATH

        if not POMPEIA_PRODUCT_PATH.fullmatch(urlsplit(url).path):
            raise ValidationError({"url": "Informe uma página de produto da Pompéia."})


class CollectionRunViewSet(viewsets.ModelViewSet):
    queryset = CollectionRun.objects.select_related("product_list", "started_by").prefetch_related(
        "jobs"
    )
    serializer_class = CollectionRunSerializer
    permission_classes = [IsAdminOrProgrammer]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at", "started_at", "finished_at", "status"]

    def create(self, request, *args, **kwargs):
        if request.user.role != User.Role.PROGRAMMER:
            raise PermissionDenied("Somente programadores podem iniciar coleta global.")
        run = create_collection_run(
            product_list=None,
            kind=CollectionRun.Kind.GLOBAL,
            user=request.user,
        )
        _record(request, "coleta.global_solicitada", run, after={"run_id": run.pk})
        return Response(CollectionRunSerializer(run).data, status=status.HTTP_202_ACCEPTED)

    def update(self, request, *args, **kwargs):
        raise PermissionDenied("Execuções são imutáveis.")

    partial_update = update

    def destroy(self, request, *args, **kwargs):
        raise PermissionDenied("Execuções não podem ser excluídas.")

    @action(detail=True, methods=["get"], url_path="eventos")
    def events(self, request, pk=None):
        run = self.get_object()
        return Response(CollectionEventSerializer(run.collectionevent_set.all(), many=True).data)


class ImportPreviewView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(request=ImportPreviewSerializer, responses={200: OPENAPI_JSON_OBJECT})
    def post(self, request):
        serializer = ImportPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        upload = serializer.validated_data["file"]
        columns = serializer.validated_data["columns"]
        rows, problems = _read_upload(upload, columns)
        if len(rows) > 5000:
            raise ValidationError("O limite de importação é 5.000 linhas por prévia.")
        digest = hashlib.sha256(
            json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        token = signing.dumps({"digest": digest}, salt="product-list-import", compress=True)
        return Response(
            {
                "preview_token": token,
                "count": len(rows),
                "problems": problems,
                "columns": _guess_columns(rows),
                "results": rows,
            }
        )


class ImportConfirmView(APIView):
    @extend_schema(request=ListImportConfirmSerializer, responses={200: OPENAPI_JSON_OBJECT})
    def post(self, request):
        token = request.data.get("preview_token", "")
        serializer = ListImportConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rows = serializer.validated_data["rows"]
        digest = hashlib.sha256(
            json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        try:
            payload = signing.loads(token, salt="product-list-import", max_age=900)
        except signing.BadSignature as error:
            raise ValidationError(
                {"preview_token": "A prévia expirou; envie o arquivo novamente."}
            ) from error
        if payload.get("digest") != digest:
            raise ValidationError({"rows": "Os dados mudaram depois da prévia."})
        product_list = serializer.validated_data["product_list"]
        errors = []
        imported = 0
        product_ids_for_discovery = set()
        with transaction.atomic():
            for index, row in enumerate(rows, start=1):
                code = str(row.get("erp_code", "")).strip()
                description = str(row.get("description", "")).strip()
                if not code or not description or len(description) > 300:
                    errors.append({"linha": index, "motivo": "Código ou descrição inválida."})
                    continue
                product, _ = MasterProduct.objects.get_or_create(
                    erp_code=code,
                    defaults={"description": description, "created_by": request.user},
                )
                product_ids_for_discovery.add(product.pk)
                _, created = ListItem.objects.get_or_create(
                    product_list=product_list,
                    product=product,
                    defaults={
                        "position": index,
                        "added_by": request.user,
                    },
                )
                if created:
                    imported += 1
                for retailer in Retailer.objects.filter(active=True):
                    Mapping.objects.get_or_create(
                        product=product,
                        retailer=retailer,
                        defaults={"status": Mapping.Status.UNRESOLVED},
                    )
        mapping_run = None
        if product_ids_for_discovery:
            mapping_run = create_discovery_run(
                product_list=product_list,
                user=request.user,
                product_ids=product_ids_for_discovery,
            )
        _record(
            request,
            "lista.importada",
            product_list,
            after={
                "imported_items": imported,
                "problem_count": len(errors),
                "mapping_run_id": mapping_run.pk if mapping_run else None,
            },
        )
        return Response(
            {
                "imported": imported,
                "problems": errors,
                "mapping_run": CollectionRunSerializer(mapping_run).data if mapping_run else None,
            }
        )


def _guess_columns(rows):
    if not rows:
        return {"erp_code": "", "description": ""}
    keys = set(rows[0])
    code = next((key for key in ("erp_code", "codigo_erp", "codigo") if key in keys), "")
    description = next(
        (key for key in ("description", "descricao", "produto", "nome") if key in keys), ""
    )
    return {"erp_code": code, "description": description}


def _read_upload(upload, column_map):
    suffix = upload.name.lower().rsplit(".", 1)[-1]
    if suffix == "csv":
        decoded = upload.read().decode("utf-8-sig", errors="strict")
        sample = decoded[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(decoded), dialect=dialect)
        source_rows = list(reader)
    else:
        workbook = load_workbook(upload, read_only=True, data_only=True)
        sheet = workbook.active
        values = list(sheet.iter_rows(values_only=True))
        workbook.close()
        headers = [str(value or "").strip() for value in values[0]] if values else []
        source_rows = [dict(zip(headers, row, strict=False)) for row in values[1:] if any(row)]
    if not source_rows:
        return [], [{"linha": 1, "motivo": "O arquivo está vazio."}]
    detected = _guess_columns(source_rows)
    code_column = column_map.get("erp_code") or detected["erp_code"]
    description_column = column_map.get("description") or detected["description"]
    if not code_column or not description_column:
        return [], [
            {"linha": 1, "motivo": "Não foi possível identificar as colunas de código e descrição."}
        ]
    rows = []
    problems = []
    seen = set()
    for index, source in enumerate(source_rows, start=2):
        code = str(source.get(code_column) or "").strip()
        description = str(source.get(description_column) or "").strip()
        if not code or not description:
            problems.append({"linha": index, "motivo": "Código ou descrição vazia."})
            continue
        if code in seen:
            problems.append({"linha": index, "motivo": f"Código ERP duplicado: {code}."})
            continue
        seen.add(code)
        rows.append({"erp_code": code, "description": description})
    return rows, problems


class SearchView(APIView):
    @extend_schema(parameters=[SearchSerializer], responses={200: OPENAPI_JSON_OBJECT})
    def get(self, request):
        serializer = SearchSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        query = serializer.validated_data["q"].strip()
        normalized = normalize_description(query)
        search_filter = Q(erp_code__icontains=query) | Q(description__icontains=query)
        if normalized:
            search_filter |= Q(normalized_description__icontains=normalized)
        digits = re.sub(r"\D", "", query)
        if len(digits) >= 8:
            search_filter |= Q(eans__gtin14__endswith=digits[-8:])
        products = list(
            MasterProduct.objects.filter(active=True)
            .filter(search_filter)
            .distinct()
            .prefetch_related(
                "eans",
                "mappings__retailer",
                "mappings__current_price__observation",
            )[:20]
        )
        result = []
        retailers = list(Retailer.objects.filter(active=True).order_by("order", "name"))
        product_ids = [product.pk for product in products]
        cutoff = timezone.now() - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
        candidates = (
            MappingCandidate.objects.filter(
                product_id__in=product_ids,
                retailer__in=retailers,
                dismissed=False,
                generated_at__gte=cutoff,
            )
            .only(
                "id",
                "product_id",
                "retailer_id",
                "dismissed",
                "external_id",
                "external_sku",
                "external_gtin",
                "product_url",
                "name",
                "brand",
                "measure",
                "observed_price",
                "generated_at",
                "score",
            )
            .order_by("-score", "id")
        )
        candidates_by_pair = {}
        for candidate in candidates:
            candidates_by_pair.setdefault((candidate.product_id, candidate.retailer_id), []).append(
                candidate
            )
        owners = dict(ProductEAN.objects.values_list("gtin14", "product_id"))
        serialized_shops = {shop.pk: RetailerSerializer(shop).data for shop in retailers}
        for product in products:
            item = SimpleNamespace(
                pk=product.pk,
                id=product.pk,
                product_id=product.pk,
                product=product,
            )
            for mapping in product.mappings.all():
                mapping._gtin_owners = owners
                mapping._trusted_names = [
                    other.catalog_name
                    for other in product.mappings.all()
                    if other.pk != mapping.pk
                    and other.status == Mapping.Status.CONFIRMED
                    and other.method
                    in (Mapping.Method.MANUAL, Mapping.Method.GTIN, Mapping.Method.URL)
                ]
            row = comparison_row(
                item,
                retailers,
                candidates_by_pair={
                    (product.pk, shop.id): candidates_by_pair.get((product.pk, shop.id), [])
                    for shop in retailers
                },
            )
            result.append(
                {
                    "product": MasterProductSerializer(product).data,
                    "state": row["state"],
                    "cells": [_serialize_cell(cell, serialized_shops) for cell in row["cells"]],
                }
            )
        return Response({"query": query, "count": len(result), "results": result})


def _unit_search_terms(term):
    return search_terms(term)


class EventStreamRenderer(BaseRenderer):
    media_type = "text/event-stream"
    format = "event-stream"
    charset = "utf-8"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return f"event: error\ndata: {json.dumps(data, default=str)}\n\n".encode()


class LiveSearchView(APIView):
    renderer_classes = [EventStreamRenderer]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "live_search"

    @extend_schema(parameters=[SearchSerializer], responses={200: OpenApiTypes.STR})
    def get(self, request):
        serializer = SearchSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        term = serializer.validated_data["q"].strip()
        if request.query_params.get("todos_tamanhos") == "1":
            term = without_size(term)
        retailers = list(Retailer.objects.filter(active=True))
        user = request.user

        def serialize(candidates):
            return [
                {
                    "external_id": c.external_id,
                    "external_sku": c.external_sku,
                    "external_gtin": c.external_gtin,
                    "name": c.name,
                    "brand": c.brand,
                    "measure": c.measure,
                    "product_url": c.product_url,
                    "observed_price": c.observed_price,
                    "evidence": c.evidence,
                }
                for c in candidates
            ]

        def search_one(retailer):
            from .catalog_sources import CatalogSource

            if not retailer.verified:
                return retailer, {"state": "conector_em_uso_nao_verificado", "candidates": []}
            try:
                source = CatalogSource(retailer, get_connector(retailer.connector_key))
                candidates = []
                searched_term = term
                for searched_term in _unit_search_terms(term):
                    found = source.search_unit(searched_term)
                    candidates = matching_candidates(term, found)
                    if candidates:
                        break
                return retailer, {
                    "state": "encontrado"
                    if candidates
                    else "nenhum_resultado_nas_consultas_executadas",
                    "searched_term": searched_term,
                    "candidates": serialize(candidates),
                }
            except ConnectorError as error:
                return retailer, {"state": error.code, "candidates": [], "message": str(error)}

        def events():
            yield "retry: 2500\n\n"
            from .catalog_api import search_index

            indexed = {}
            for retailer in retailers:
                candidates = search_index(retailer, term)
                indexed[retailer.pk] = candidates
                if candidates:
                    payload = {
                        "retailer": RetailerSerializer(retailer).data,
                        "state": "indice",
                        "candidates": serialize(candidates),
                    }
                    data = json.dumps(payload, default=str, ensure_ascii=False)
                    yield f"event: market\ndata: {data}\n\n"
            with ThreadPoolExecutor(max_workers=max(1, len(retailers))) as pool:
                futures = [pool.submit(search_one, retailer) for retailer in retailers]
                for future in as_completed(futures):
                    retailer, result = future.result()
                    if indexed.get(retailer.pk):
                        previous = serialize(indexed[retailer.pk])
                        seen = {c["external_id"] for c in result["candidates"]}
                        result["candidates"].extend(
                            c for c in previous if c["external_id"] not in seen
                        )
                        if not result.get("state") == "encontrado":
                            result["state"] = "indice"
                    payload = {"retailer": RetailerSerializer(retailer).data, **result}
                    data = json.dumps(payload, ensure_ascii=False, default=str)
                    yield f"event: market\ndata: {data}\n\n"
            yield f"event: done\ndata: {json.dumps({'query': term, 'user_id': user.pk})}\n\n"

        response = StreamingHttpResponse(events(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response


class CollectionProgressView(APIView):
    @extend_schema(responses={200: OpenApiTypes.STR})
    def get(self, request, run_id):
        run_record = CollectionRun.objects.filter(pk=run_id).first()
        if run_record is None:
            raise NotFound("Execução não encontrada.")
        if run_record.product_list_id is None and request.user.role not in {
            User.Role.PROGRAMMER,
            User.Role.ADMIN,
        }:
            raise PermissionDenied("Acompanhar coleta global exige perfil administrativo.")

        def events():
            sent = None
            while True:
                run = CollectionRun.objects.get(pk=run_id)
                completed = run.jobs.filter(
                    status__in=[
                        CollectionJob.Status.COMPLETE,
                        CollectionJob.Status.FAILED,
                        CollectionJob.Status.DEFERRED,
                    ]
                ).count()
                total = run.jobs.count()
                payload = {
                    "id": run.pk,
                    "status": run.status,
                    "completed": completed,
                    "total": total,
                    "coverage_by_retailer": run.coverage_by_retailer,
                }
                serialized = json.dumps(payload, ensure_ascii=False)
                if serialized != sent:
                    yield f"event: progress\ndata: {serialized}\n\n"
                    sent = serialized
                if run.status in {
                    CollectionRun.Status.COMPLETE,
                    CollectionRun.Status.PARTIAL,
                    CollectionRun.Status.FAILED,
                    CollectionRun.Status.PAUSED,
                }:
                    break
                yield ": keep-alive\n\n"
                time.sleep(2)

        response = StreamingHttpResponse(events(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response


class MarketHealthView(APIView):
    permission_classes = [IsAdminOrProgrammer]

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from .health import connector_status

        now = timezone.now()
        data = []
        for retailer in Retailer.objects.filter(active=True):
            state, _ = RetailerNetworkState.objects.get_or_create(retailer=retailer)
            total = Mapping.objects.filter(
                retailer=retailer, status=Mapping.Status.CONFIRMED
            ).count()
            priced = CurrentPrice.objects.filter(
                mapping__retailer=retailer,
                mapping__status=Mapping.Status.CONFIRMED,
                observation__status=PriceObservation.Status.SUCCESS,
                observation__observed_at__gte=now
                - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS),
            ).count()
            from django.db.models import Min

            queue = CollectionJob.objects.filter(
                retailer=retailer, run__status__in=["na_fila", "executando"]
            )
            queue_rows = queue.values("status").annotate(
                count=Count("id"), oldest=Min("created_at")
            )
            data.append(
                {
                    "queue": list(queue_rows),
                    "retailer": RetailerSerializer(retailer).data,
                    "verified": retailer.verified,
                    "connector": connector_status(retailer),
                    "list_total": Mapping.objects.filter(
                        retailer=retailer, product__active=True
                    ).count(),
                    "confirmed_mappings": total,
                    "fresh_prices": priced,
                    "coverage_percent": round(priced * 100 / total, 1) if total else 0,
                    "failures_24h": CollectionJob.objects.filter(
                        retailer=retailer,
                        status=CollectionJob.Status.FAILED,
                        updated_at__gte=now - timedelta(hours=24),
                    ).count(),
                    "paused": bool(state.paused_until and state.paused_until > now),
                    "paused_until": state.paused_until,
                    "last_http_status": state.last_http_status,
                    "last_error": state.last_error,
                    "last_success_at": state.last_success_at,
                }
            )
        return Response(data)

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        from .health import verify_connector

        retailer = Retailer.objects.filter(slug=request.data.get("mercado"), active=True).first()
        if not retailer:
            raise ValidationError({"mercado": "Mercado ativo não encontrado."})
        state = RetailerNetworkState.objects.filter(retailer=retailer).first()
        if state and state.is_paused:
            raise ValidationError("A rede está pausada.")
        return Response(verify_connector(retailer))


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user").all()
    serializer_class = AuditLogSerializer
    permission_classes = [IsAdminOrProgrammer]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at", "action", "entity"]

    def get_queryset(self):
        queryset = super().get_queryset()
        action_filter = self.request.query_params.get("acao")
        entity_filter = self.request.query_params.get("entidade")
        if action_filter:
            queryset = queryset.filter(action=action_filter)
        if entity_filter:
            queryset = queryset.filter(entity=entity_filter)
        return queryset


def _pause_retailer(retailer, error):
    paused_until = timezone.now() + timedelta(minutes=30 if error.http_status == 429 else 360)
    for market in Retailer.objects.filter(connector_key=retailer.connector_key):
        state, _ = RetailerNetworkState.objects.get_or_create(retailer=market)
        state.last_http_status = error.http_status
        state.last_error = str(error)[:500]
        state.paused_until = paused_until
        state.save()
    CollectionEvent.objects.create(
        retailer=retailer,
        stage="acesso_limitado",
        message=str(error)[:500],
        http_status=error.http_status,
    )


@extend_schema(responses={200: OPENAPI_JSON_OBJECT})
@api_view(["GET"])
@permission_classes([AllowAny])
def healthz(request):
    return JsonResponse({"status": "ok"})


@extend_schema(responses={200: OPENAPI_JSON_OBJECT, 503: OPENAPI_JSON_OBJECT})
@api_view(["GET"])
@permission_classes([AllowAny])
def readyz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status": "not_ready", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ready", "database": "ok"})
