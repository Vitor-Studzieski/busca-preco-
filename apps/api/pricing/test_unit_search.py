import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .connectors.base import Candidate, PriceQuote
from .connectors.tauste_feed import FeedUnavailable
from .models import Retailer
from .unit_search import matching_candidates, search_terms
from .views import _unit_search_terms


class UnitSearchTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            email="search@example.test", display_name="Teste", password="test-password"
        )
        self.client = APIClient()
        self.client.force_authenticate(user)
        Retailer.objects.create(
            slug="test-market",
            name="Mercado",
            network="Teste",
            unit="01",
            base_url="https://example.com",
            connector_key="teste",
            verified=True,
        )

    def test_measure_variants(self):
        self.assertEqual(
            _unit_search_terms("coca cola 2 litros"),
            ["coca cola 2l", "coca cola 2 litros", "coca cola"],
        )

    def test_guarana_spelling_and_accents(self):
        candidates = [
            Candidate(str(i), "", "", name, "", "", "", Decimal("10"))
            for i, name in enumerate(
                [
                    "Refrigerante Guaraná Antarctica 2L",
                    "Guaraná Antartica Zero 2L",
                    "Suco de Guaraná Antarctica 2L",
                    "Guaraná Antarctica 1L",
                ]
            )
        ]
        self.assertIn("guarana antarctica 2l", search_terms("guaraná antartica 2 litros"))
        self.assertEqual(matching_candidates("guarana antartica 2l", candidates), candidates[:1])
        self.assertEqual(
            matching_candidates("Guaraná Antarctica zero 2L", candidates), candidates[1:2]
        )
        atacadao = Candidate(
            "5",
            "",
            "",
            "Refrigerante Guaraná Antarctica 2,5L",
            "Antarctica",
            "un",
            "",
            Decimal("8"),
        )
        self.assertEqual(matching_candidates("guarana antartica", [atacadao]), [atacadao])

    @patch("pricing.views.get_connector")
    def test_guarana_retries_canonical_spelling(self, factory):
        calls = []
        candidate = Candidate("1", "", "", "Guaraná Antarctica 2L", "", "", "", Decimal("8"))

        def search(retailer, term, limit):
            calls.append(term)
            return [candidate] if term == "guarana antarctica 2l" else []

        factory.return_value = SimpleNamespace(search_candidates=search)
        response = self.client.get("/api/v1/busca/ao-vivo/", {"q": "guarana antartica 2l"})
        body = b"".join(response.streaming_content).decode()
        self.assertIn('"state": "encontrado"', body)
        self.assertIn("Guaraná Antarctica 2L", body)
        self.assertIn("guarana antarctica 2l", calls)

    @patch("pricing.views.get_connector")
    def test_store_search_without_list_preserves_all_returned_prices(self, factory):
        calls = []
        candidates = [
            Candidate(
                str(i), str(i), "", "Coca Cola 2L", "", "", "", observed_price=Decimal("9.99")
            )
            for i in range(1, 9)
        ]

        def search(retailer, term, limit):
            calls.append(term)
            return candidates if term == "coca cola 2l" else []

        factory.return_value = SimpleNamespace(search_candidates=search)
        response = self.client.get(
            "/api/v1/busca/ao-vivo/",
            {"q": "coca cola 2 litros"},
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 200)
        body = b"".join(response.streaming_content).decode()
        market = next(block for block in body.split("\n\n") if block.startswith("event: market"))
        payload = json.loads(market.split("\ndata: ", 1)[1])
        self.assertEqual(calls, ["coca cola 2l"])
        self.assertEqual(len(payload["candidates"]), 8)
        self.assertTrue(all(item["observed_price"] == "9.99" for item in payload["candidates"]))

    def test_only_requested_product_and_size(self):
        names = [
            "COCA COLA PET 2L",
            "COCA COLA ZERO 2L",
            "COCA COLA 1L",
            "SUCO DE CAJU 2L",
            "COPO COCA COLA 1,2L",
            "COCA COLA 2L + FANTA 2L",
            "COCA COLA 2000ML",
            "COCA COLA SEM AÇÚCAR 2L",
        ]
        candidates = [
            Candidate(str(i), "", "", name, "", "", "", Decimal("10"))
            for i, name in enumerate(names)
        ]
        matches = matching_candidates("coca cola 2 litros", candidates)
        self.assertCountEqual([c.name for c in matches], [names[0], names[6]])
        self.assertEqual(
            [c.name for c in matching_candidates("coca cola zero 2l", candidates)],
            [names[1], names[7]],
        )

    def test_rejects_accessories_flavors_and_multipacks(self):
        names = [
            "Refrigerante Coca Cola PET 2L",
            "Copo Coca Cola 2L",
            "Suco sabor Coca Cola 2L",
            "Bala Coca Cola 2L",
            "Coca Cola Zero 2L",
            "Coca Cola 6 x 2L",
            "Coca Cola 1L + 1L",
            "Coca Cola Cherry 2L",
        ]
        candidates = [
            Candidate(str(i), "", "", name, "", "", Decimal("10")) for i, name in enumerate(names)
        ]
        self.assertEqual(
            [c.name for c in matching_candidates("coca cola 2 litros", candidates)], [names[0]]
        )

    def test_rejects_different_food_variants_and_sizes(self):
        names = [
            "Leite integral 1L",
            "Leite desnatado 1L",
            "Leite condensado 1L",
            "Bebida láctea leite integral 1L",
            "Leite integral 2L",
        ]
        candidates = [
            Candidate(str(i), "", "", name, "", "", Decimal("10")) for i, name in enumerate(names)
        ]
        matches = matching_candidates("leite integral 1 litro", candidates)
        self.assertEqual([c.name for c in matches], [names[0]])

    def test_barcode_requires_exact_identity(self):
        candidates = [
            Candidate("1", "12345678", "7891234567890", "Arroz", "", "", None),
            Candidate("2", "", "7891234567891", "Feijão", "", "", None),
        ]
        self.assertEqual(matching_candidates("7891234567890", candidates), candidates[:1])
        self.assertEqual(matching_candidates("7891234567899", candidates), [])

    def test_name_search_returns_sizes_and_flavors(self):
        candidates = [
            Candidate(str(i), "", "", name, "", "un", "", Decimal("10"))
            for i, name in enumerate(
                [
                    "Salgadinho Doritos Nacho 60g",
                    "Doritos Pizza 78g",
                    "Salgadinho Doritos 120g",
                    "Caneca Doritos 300ml",
                    "Batata Ruffles 100g",
                ]
            )
        ]
        self.assertCountEqual(matching_candidates("Doritos", candidates), candidates[:3])

    @patch("pricing.views.get_connector")
    def test_all_sizes_removes_only_requested_measure(self, factory):
        calls = []
        candidates = [
            Candidate(str(i), "", "", name, "", "", "", Decimal("10"))
            for i, name in enumerate(["Doritos 60g", "Doritos 120g"])
        ]

        def search(retailer, term, limit):
            calls.append(term)
            return candidates

        factory.return_value = SimpleNamespace(search_candidates=search)
        response = self.client.get(
            "/api/v1/busca/ao-vivo/", {"q": "Doritos 60g", "todos_tamanhos": "1"}
        )
        body = b"".join(response.streaming_content).decode()
        self.assertEqual(calls, ["doritos"])
        self.assertIn("Doritos 60g", body)
        self.assertIn("Doritos 120g", body)

    @patch("pricing.connectors.retailers.TausteConnector.search_home_candidates", return_value=[])
    @patch("pricing.connectors.tauste_feed.load_feed")
    def test_tauste_uses_authorized_catalog_price(self, load_feed, home):
        Retailer.objects.update(active=False)
        Retailer.objects.create(
            slug="tauste-marilia",
            name="Tauste",
            network="Tauste",
            unit="Marília",
            base_url="https://tauste.com.br/marilia/",
            connector_key="tauste",
            verified=True,
        )
        load_feed.return_value = {
            "1": PriceQuote(
                "1",
                "123",
                "",
                "Coca Cola 2L",
                "",
                "",
                Decimal("10.50"),
                None,
                None,
                "unidade",
                "disponivel",
                "",
                evidence={"source": "tauste-marilia-feed", "observed_at": "2026-12-16T12:00:00Z"},
            )
        }
        response = self.client.get("/api/v1/busca/ao-vivo/", {"q": "coca cola 2 litros"})
        body = b"".join(response.streaming_content).decode()
        market = next(block for block in body.split("\n\n") if block.startswith("event: market"))
        payload = json.loads(market.split("\ndata: ", 1)[1])
        self.assertEqual(payload["candidates"][0]["observed_price"], "10.50")
        self.assertEqual(payload["candidates"][0]["evidence"]["source"], "tauste-marilia-feed")

    @patch("pricing.connectors.retailers.TausteConnector.search_home_candidates", return_value=[])
    @patch(
        "pricing.connectors.tauste_feed.load_feed", side_effect=FeedUnavailable("Catálogo ausente")
    )
    def test_tauste_missing_catalog_is_reported(self, load_feed, home):
        Retailer.objects.update(active=False)
        Retailer.objects.create(
            slug="tauste-marilia",
            name="Tauste",
            network="Tauste",
            unit="Marília",
            base_url="https://tauste.com.br/marilia/",
            connector_key="tauste",
            verified=True,
        )
        response = self.client.get("/api/v1/busca/ao-vivo/", {"q": "coca cola 2 litros"})
        body = b"".join(response.streaming_content).decode()
        market = next(block for block in body.split("\n\n") if block.startswith("event: market"))
        payload = json.loads(market.split("\ndata: ", 1)[1])
        self.assertEqual(payload["state"], "tauste_feed_missing")
        self.assertIn("Catálogo ausente", payload["message"])
