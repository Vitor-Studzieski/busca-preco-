from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import insights
from .catalog_api import CatalogSyncView, CatalogView, ConnectorHealthView
from .views import (
    AccountViewSet,
    AuditLogViewSet,
    AuthMeView,
    ChangePasswordView,
    CollectionProgressView,
    CollectionRunViewSet,
    ImportConfirmView,
    ImportPreviewView,
    ListItemDetailView,
    LiveSearchView,
    LoginView,
    LogoutView,
    MappingViewSet,
    MarketHealthView,
    MasterProductViewSet,
    ProductListViewSet,
    RetailerViewSet,
    SearchView,
    csrf_token,
    healthz,
    readyz,
)

router = DefaultRouter()
router.register("usuarios", AccountViewSet, basename="usuarios")
router.register("mercados", RetailerViewSet, basename="mercados")
router.register("produtos", MasterProductViewSet, basename="produtos")
router.register("listas", ProductListViewSet, basename="listas")
router.register("mapeamentos", MappingViewSet, basename="mapeamentos")
router.register("execucoes", CollectionRunViewSet, basename="execucoes")
router.register("auditoria", AuditLogViewSet, basename="auditoria")

urlpatterns = [
    path("catalogo/", CatalogView.as_view()),
    path("catalogo/sincronizar/<slug:mercado>/", CatalogSyncView.as_view()),
    path("saude/conectores/", ConnectorHealthView.as_view()),
    path("operacao/ofertas/", insights.supplements),
    path("operacao/testar/<int:retailer_id>/", insights.probe),
    path("listas/<int:list_id>/historico/", insights.series),
    path("relatorios/<int:pk>/", insights.archive),
    path("operacao/", insights.operations),
    path("operacao/agenda/", insights.configure),
    path("operacao/catalogo/", insights.enrich),
    path("auth/csrf/", csrf_token, name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/me/", AuthMeView.as_view(), name="auth-me"),
    path("auth/password/", ChangePasswordView.as_view(), name="auth-password"),
    path("listas/importar/previa/", ImportPreviewView.as_view(), name="list-import-preview"),
    path("listas/importar/confirmar/", ImportConfirmView.as_view(), name="list-import-confirm"),
    path(
        "listas/<int:list_id>/itens/<int:item_id>/",
        ListItemDetailView.as_view(),
        name="list-item-detail",
    ),
    path("busca/", SearchView.as_view(), name="catalog-search"),
    path("busca/ao-vivo/", LiveSearchView.as_view(), name="live-search"),
    path(
        "execucoes/<int:run_id>/progresso/",
        CollectionProgressView.as_view(),
        name="run-progress",
    ),
    path("saude/mercados/", MarketHealthView.as_view(), name="market-health"),
    path("healthz/", healthz, name="healthz"),
    path("readyz/", readyz, name="readyz"),
    path("", include(router.urls)),
]
