from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase

from .catalog_engine import evaluate, index_candidate, match_product, normalize_name
from .catalog_service import search_pages, search_terms
from .catalog_sources import CatalogPage, CatalogSource
from .catalog_sync import enqueue_sync, process_sync_page
from .connectors import Candidate, ConnectorError
from .connectors.http import SafeHTTPClient
from .management.commands.seed_markets import MARKETS
from .models import CellState, CollectionRun, Mapping, MasterProduct, Retailer
from .states import finalize_cells, initialize_cells


class CatalogEngineTests(TestCase):
    def setUp(self):
        self.market = Retailer.objects.create(slug="teste", name="Teste", connector_key="pompeia")
        self.product = MasterProduct.objects.create(
            erp_code="123", description="LEITE TESTE INTEGRAL 1L", brand="Teste"
        )

    def item(self, name="LEITE TESTE INTEGRAL 1000ML", brand="Teste", key="1"):
        return index_candidate(self.market, Candidate(key, key, "", name, brand, "", ""))

    def test_lider_catalog_pagination_resumes_and_detects_repeated_pages(self):
        self.market.connector_key = "lider"
        connector = MagicMock()
        candidates = [Candidate(str(i), "", "", f"Produto {i}", "", "", "") for i in range(30)]
        connector.catalog_search_page.return_value = candidates
        source = CatalogSource(self.market, connector)
        first = next(source.iter_catalog({"strategy": "terms"}))
        self.assertEqual(first.cursor["page"], 2)
        second = next(source.iter_catalog(first.cursor))
        self.assertEqual(second.reason, "paginacao_repetida")
        self.assertEqual(second.items, [])
        self.assertNotIn("page", second.cursor)

    def test_complementary_search_reports_pending_pages(self):
        self.market.connector_key = "lider"
        connector = MagicMock()
        connector.catalog_search_page.return_value = [
            Candidate(str(i), "", "", f"Produto {i}", "", "", "") for i in range(30)
        ]
        pages = list(search_pages(connector, self.market, "leite"))
        self.assertTrue(pages[-1][1])
        self.assertEqual(len(pages), settings.CATALOG_SEARCH_PAGE_BUDGET)

    def test_search_terms_excludes_size_only(self):
        self.product.measure_amount = Decimal("1000")
        self.product.measure_unit = "ml"
        self.product.save()
        self.assertNotIn("1000ml", search_terms(self.product))

    def test_normalization_and_vetoes(self):
        normalized = normalize_name("BEB 6X200ML")
        self.assertEqual(normalized.total_measure, Decimal("1200"))
        self.assertEqual(normalized.pack_quantity, 6)
        self.assertIn(
            "identidade_protegida",
            evaluate(self.product, self.item("LEITE TESTE DESNATADO 1L"))["vetoes"],
        )
        self.assertIn("marca_diferente", evaluate(self.product, self.item(brand="Outra"))["vetoes"])
        self.assertIn(
            "medida_diferente",
            evaluate(self.product, self.item("LEITE TESTE INTEGRAL 500ML"))["vetoes"],
        )

    def test_numeric_score_and_ambiguity(self):
        self.item()
        layer, item, ranked = match_product(self.product, self.market)
        self.assertEqual(layer, "B")
        self.assertIsInstance(ranked[0][1]["score"], float)
        self.item(key="2")
        self.assertEqual(match_product(self.product, self.market)[0], "C")

    def test_all_cells_have_explicit_state(self):
        run = CollectionRun.objects.create(kind="global")
        initialize_cells(run, [self.product.pk], [self.market.pk])
        counts = finalize_cells(run)
        self.assertEqual(counts[CellState.State.PARTIAL], 1)
        self.assertEqual(run.cell_states.count(), 1)

    def test_confirmed_mapping_requires_direct_key(self):
        mapping = Mapping(product=self.product, retailer=self.market, status="confirmado")
        self.assertFalse(mapping.has_direct_key)

    def test_seed_configuration(self):
        call_command("seed_markets", verbosity=0)
        self.assertEqual(len(MARKETS), 6)
        for config in MARKETS:
            market = Retailer.objects.get(slug=config["slug"])
            self.assertEqual(market.connector_key, config["connector_key"])
            self.assertEqual(market.public_config, config["public_config"])
            self.assertFalse(market.verified)

    def test_cross_host_redirect_blocked(self):
        client = SafeHTTPClient(frozenset({"www.example.com", "other.example.com"}))
        response = MagicMock(status_code=302, headers={"location": "https://other.example.com/p"})
        transport = MagicMock()
        transport.__enter__.return_value.stream.return_value.__enter__.return_value = response
        with (
            patch.object(client, "_validate_public_dns"),
            patch.object(client, "_check_robots"),
            patch.object(client, "_wait_for_host"),
            patch("pricing.connectors.http.httpx.Client", return_value=transport),
            self.assertRaises(ConnectorError),
        ):
            client.get("https://www.example.com/p")

    def test_sync_resumes_and_deduplicates(self):
        self.market.verified = True
        self.market.save()
        run = enqueue_sync(self.market)
        candidate = Candidate("1", "1", "", "Leite Teste 1L", "Teste", "", "")
        pages = [
            CatalogPage([candidate], {"term": 1}, False),
            CatalogPage([candidate], {"done": True}, True),
        ]
        with patch("pricing.catalog_sync.CatalogSource") as source:
            source.return_value.connector.http.request_count = 0
            source.return_value.iter_catalog.side_effect = lambda cursor: iter(
                [pages[bool(cursor)]]
            )
            process_sync_page()
            run.refresh_from_db()
            self.assertEqual(run.cursor, {"term": 1})
            process_sync_page()
        run.refresh_from_db()
        self.assertEqual(run.status, "completa")
        self.assertEqual(run.items_seen_unique, 1)

    def test_tauste_mode_and_deployment(self):
        compose = (settings.PROJECT_ROOT / "docker-compose.yml").read_text()
        railway = (settings.PROJECT_ROOT / ".railway/railway.ts").read_text()
        self.assertIn("TAUSTE_MODE: feed", compose)
        self.assertIn('TAUSTE_MODE: "feed"', railway)
        self.assertIn('"/feeds": workerFeeds', railway)
        self.assertIn('"/feeds": apiFeeds', railway)

    def test_host_pause_is_shared(self):
        from .connectors import AccessLimited

        client = SafeHTTPClient(frozenset({"www.example.com"}))
        client._pause_host("www.example.com", 429)
        with self.assertRaises(AccessLimited):
            SafeHTTPClient(frozenset({"www.example.com"}))._wait_for_host("www.example.com")
