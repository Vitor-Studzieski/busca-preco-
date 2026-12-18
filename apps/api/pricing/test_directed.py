import gzip
import json
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import TestCase, override_settings

from .catalog_service import discover
from .catalog_sources import CatalogSource
from .connectors import Candidate
from .connectors.retailers import PompeiaConnector
from .directed_search import search_terms
from .models import CellState, CollectionJob, CollectionRun, Mapping, MasterProduct, Retailer

FIXTURES = settings.PROJECT_ROOT / "tests/fixtures/v2"


class DirectedTests(TestCase):
    def setUp(self):
        self.product = MasterProduct.objects.create(
            erp_code="201792", description="ACHOC.TODDYNHO 200ML", brand="Toddynho"
        )
        self.market = Retailer.objects.create(
            slug="lider-pompeia", connector_key="lider", public_config={"store_path": "/1"}
        )

    def test_query_ladder(self):
        terms = search_terms(self.product)
        self.assertIn("toddynho achocolatado 200 ml", terms)
        self.assertIn("toddynho bebida láctea", terms)
        self.assertEqual(terms[-1], "toddynho")
        self.assertNotIn(self.product.erp_code, terms)

    def test_full_pompeia_response(self):
        folder = FIXTURES / "pompeia-l02"
        rows = json.loads((folder / "contagens.json").read_text())
        for i, (term, total, _) in enumerate(rows):
            with gzip.open(folder / f"{i}.gz") as f:
                payload = json.load(f)
            self.assertEqual(
                len(PompeiaConnector.parse_candidates(payload["return"], term, "897", None)), total
            )

    @override_settings(CATALOG_SEARCH_PAGE_BUDGET=1)
    def test_cursor_survives_worker_change(self):
        run = CollectionRun.objects.create(kind=CollectionRun.Kind.DISCOVERY)
        mapping = Mapping.objects.create(product=self.product, retailer=self.market)
        job = CollectionJob.objects.create(
            product=self.product,
            retailer=self.market,
            run=run,
            mapping=mapping,
            kind=CollectionJob.Kind.DISCOVERY,
            idempotency_key="cursor",
        )
        connector = MagicMock()
        connector.catalog_search_page.side_effect = [
            [Candidate(str(i), "", "", "Outro", "", "", "") for i in range(30)],
            [],
        ]
        with patch("pricing.catalog_service.search_terms", return_value=["toddynho"]):
            self.assertIs(discover(job, connector), False)
            self.assertEqual(CellState.objects.get().evidence["cursor"]["page"], 2)
            discover(CollectionJob.objects.get(pk=job.pk), connector)
        self.assertEqual(
            [call.args[2] for call in connector.catalog_search_page.call_args_list], [1, 2]
        )

    def test_sitemap_is_not_proof(self):
        connector = MagicMock()
        connector.http.get.return_value = (
            gzip.decompress((FIXTURES / "lider-pompeia/sitemap.xml.gz").read_bytes()),
            "",
            200,
        )
        pages = list(CatalogSource(self.market, connector).iter_catalog())
        self.assertFalse(pages[-1].complete)
        self.assertTrue(pages[0].items)

    def test_missing_flavor_is_reviewable_but_conflict_is_vetoed(self):
        from .catalog_engine import index_candidate, match_product

        self.product.description = "ACHOC TODDYNHO MORANGO 200ML"
        self.product.save()
        index_candidate(
            self.market, Candidate("1", "", "", "Achocolatado Toddynho 200ml", "Toddynho", "", "")
        )
        layer, chosen, ranked = match_product(self.product, self.market)
        self.assertEqual(layer, "C")
        self.assertIsNone(chosen)
        self.assertEqual(ranked[0][1]["attributes"]["sabor"], "desconhecido")
        self.assertEqual(ranked[0][1]["vetoes"], [])
        index_candidate(
            self.market,
            Candidate("1", "", "", "Achocolatado Toddynho baunilha 200ml", "Toddynho", "", ""),
        )
        self.assertEqual(match_product(self.product, self.market)[0], "D")

    def test_assisted_review_is_separate_from_automatic_collection(self):
        from django.utils import timezone
        from rest_framework.test import APIClient

        from .models import CurrentPrice, ManualPrice, MappingCandidate, MatchLabel, User

        self.market.base_url = "https://www.smlider.com.br/1"
        self.market.save()
        actor = User.objects.create_user(
            email="review@example.test", password="teste-123456", display_name="Revisão"
        )
        client = APIClient()
        client.force_authenticate(actor)
        mapping = Mapping.objects.create(
            product=self.product, retailer=self.market, status=Mapping.Status.CANDIDATE
        )
        base = f"/api/v1/mapeamentos/{mapping.pk}/"
        body = {
            "product_url": "https://www.smlider.com.br/1/produto/m/leite-123",
            "price": "4.50",
            "observed_at": timezone.now().isoformat(),
        }
        result = client.post(base + "preco-manual/", body, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(ManualPrice.objects.get().author, actor)
        self.assertFalse(CurrentPrice.objects.exists())
        self.assertEqual(client.get(base).data["manual_price"]["source"], "manual")
        body["product_url"] = body["product_url"].replace("/1/", "/2/")
        self.assertEqual(client.post(base + "preco-manual/", body, format="json").status_code, 400)
        ids = [
            MappingCandidate.objects.create(
                product=self.product, retailer=self.market, external_id=str(i), name="Teste"
            ).pk
            for i in range(3)
        ]
        result = client.post(base + "nenhum-destes/", {"candidate_ids": ids}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(MatchLabel.objects.filter(label="diferente").count(), 3)
        mapping.refresh_from_db()
        self.assertEqual(mapping.status, Mapping.Status.UNRESOLVED)

    def test_pasted_confianca_url_matches_saved_product(self):
        from .connectors.retailers import ConfiancaConnector, IdentityMismatch

        folder = FIXTURES / "confianca-marilia"
        self.market.base_url = "https://www.confianca.com.br/marilia"
        self.market.public_config = {"price_list": "DefaultPriceListEsmeralda"}
        connector = ConfiancaConnector()
        connector.http = MagicMock()
        for i, (url, _, _) in enumerate(json.loads((folder / "contagens.json").read_text())):
            body = gzip.decompress((folder / f"{i}.gz").read_bytes())
            connector.http.get.return_value = body, url, 200
            row = connector.candidate_from_url(self.market, url)
            self.assertEqual(row.external_id, url.split("/")[-1])
            wrong = url + "0"
            connector.http.get.return_value = body, wrong, 200
            with self.assertRaises(IdentityMismatch):
                connector.candidate_from_url(self.market, wrong)

    def test_atacadao_pasted_link_requires_same_path_and_seller(self):
        from .connectors.retailers import AtacadaoConnector, IdentityMismatch

        folder = FIXTURES / "atacadao-marilia"
        payload = json.loads(gzip.decompress((folder / "0.gz").read_bytes()))
        edges = payload["products"]["edges"]
        config = dict(
            seller="atacadaobr630", postal_code="17507-650", sales_channel="1", region_id="test"
        )
        connector = AtacadaoConnector()
        url = connector._product_url(edges[0]["node"])
        with patch.object(connector, "_search", return_value=(config, {}, edges)):
            row = connector.candidate_from_url(self.market, url)
            self.assertEqual(row.product_url, url)
            self.assertIn("image_url", row.evidence)
            config["seller"] = "outra-loja"
            with self.assertRaises(IdentityMismatch):
                connector.candidate_from_url(self.market, url)

    def test_brand_names_require_support_from_description(self):
        from .normalization import equivalent_brand

        self.assertTrue(
            equivalent_brand(
                "crystal",
                "Água Crystal",
                "AGUA MIN.CRYSTAL C/GAS 500ML",
                "AGUA MINERAL CRYSTAL C/ GAS 500ML",
            )
        )
        self.assertFalse(
            equivalent_brand("carolina", "VeryGurt", "BEB.LACT.CAROLINA", "BEB LACTEA CAROLINA")
        )
        self.assertFalse(
            equivalent_brand(
                "cocacola", "Coca-Cola sem açúcar", "COCA COLA 1L", "COCA COLA ZERO 1L"
            )
        )
        self.assertTrue(
            equivalent_brand(
                "cocacola", "Coca-Cola sem açúcar", "COCA COLA ZERO 1L", "COCA COLA ZERO 1L"
            )
        )

    def test_tauste_public_requires_authorization_and_respects_block(self):
        self.market.public_config = {"store_path": "/marilia"}
        from .connectors import AccessLimited, ConnectorUnverified, get_connector

        with patch.dict("os.environ", TAUSTE_MODE="public", TAUSTE_PUBLIC_AUTHORIZED="0"):
            with self.assertRaises(ConnectorUnverified):
                get_connector("tauste")
        with patch.dict("os.environ", TAUSTE_MODE="public", TAUSTE_PUBLIC_AUTHORIZED="1"):
            connector = get_connector("tauste")
            with patch.object(
                connector.http, "get", side_effect=AccessLimited(405, "Pausa")
            ) as get:
                with self.assertRaises(AccessLimited):
                    connector.search_candidates(self.market, "leite")
                self.assertEqual(get.call_count, 1)

    def test_recheck_requires_fresh_quote_and_same_identity(self):
        from decimal import Decimal

        from .connectors.retailers import LiderConnector
        from .models import CurrentPrice, PriceObservation
        from .worker import _recheck_brand

        self.product.brand = "Crystal"
        self.product.description = "AGUA MIN.CRYSTAL C/GAS 1,5L"
        self.product.save()
        url = "https://www.smlider.com.br/1/produto/m/agua-mineral-crystal-cgas-15l-161740"
        self.market.base_url = "https://www.smlider.com.br/1"
        self.market.save()
        mapping = Mapping.objects.create(
            product=self.product,
            retailer=self.market,
            status=Mapping.Status.DIVERGENT,
            external_id="161740",
            external_sku="00224819",
            product_url=url,
            catalog_name="AGUA MINERAL CRYSTAL C/GAS 1,5L",
            evidence={"divergence": ["marca diferente"]},
        )
        PriceObservation.objects.create(
            mapping=mapping, product_url=url, regular_price=Decimal("3.99")
        )
        job = CollectionJob.objects.create(
            mapping=mapping,
            product=self.product,
            retailer=self.market,
            kind="coletar",
            run=CollectionRun.objects.create(kind="global", totals={"recheck_brand": True}),
            idempotency_key="recheck",
        )
        connector = LiderConnector()
        connector.http = MagicMock()
        connector.http.get.return_value = (
            gzip.decompress((FIXTURES / "marcas/50.gz").read_bytes()),
            url,
            200,
        )
        with patch("pricing.worker.get_connector", return_value=connector):
            self.product.brand = "Outra"
            _recheck_brand(job)
            self.assertFalse(CurrentPrice.objects.exists())
            self.product.brand = "Crystal"
            _recheck_brand(job)
            mapping.refresh_from_db()
            self.assertEqual(mapping.status, Mapping.Status.CONFIRMED)
            self.assertEqual(CurrentPrice.objects.get().observation.run_id, job.run_id)

    def test_brand_and_line_must_both_be_present(self):
        from .normalization import equivalent_brand

        self.assertFalse(equivalent_brand("garoto", "Baton", "CHOC GAROTO 16G", "BATON GAROTO 16g"))
        self.assertTrue(
            equivalent_brand("garoto", "Baton", "CHOC GAROTO BATON 16G", "BATON GAROTO 16g")
        )
        self.assertFalse(
            equivalent_brand("sprite", "COCA COLA", "REFRIG SPRITE", "Refrigerante Sprite")
        )
