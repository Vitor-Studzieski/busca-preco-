import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from .comparison import create_collection_run, create_discovery_run
from .connectors.base import Candidate, ConnectorError, PriceQuote
from .connectors.http import SafeHTTPClient
from .connectors.retailers import (
    AtacadaoConnector,
    ConfiancaConnector,
    LiderResultParser,
    PompeiaConnector,
    TausteDetailParser,
    TausteSearchParser,
    _lider_product_state,
    _tauste_product_state,
)
from .management.commands.import_product_list import read_source
from .models import (
    CollectionJob,
    CurrentPrice,
    ListItem,
    Mapping,
    MappingCandidate,
    MasterProduct,
    PriceObservation,
    ProductEAN,
    ProductList,
    Retailer,
)
from .normalization import (
    generate_search_terms,
    hard_match_veto,
    normalize_description,
    normalize_gtin,
    parse_measurements,
)
from .worker import process_one_job

User = get_user_model()


class NormalizationTests(TestCase):
    def test_strict_identity_rejects_variant_size_and_package_changes(self):
        from .auto_mapping import strict_catalog_identity

        pairs = [
            ("LING.TOSCANA C/PIMENTA POMPEIA KG", "LINGUICA TOSCANA SEM PIMENTA POMPEIA KG"),
            ("MILHO VERDE FUGINI SC 170G", "MILHO VERDE FUGINI SC 200G"),
            ("LEITE TP ITAMBE DESNATADO 1L", "LEITE TP HERCULES DESNATADO 1L"),
            ("REFRIG.COCA PET RET.2L", "REFRIGERANTE COCA COLA 2L"),
            ("CERV.SKOL LT 350ML C/12UN", "CERVEJA SKOL LATA 350ML"),
            ("PIZZA DA CASA CALABRESA KG", "PIZZA TROIANA DA CASA KG"),
        ]
        for master, candidate in pairs:
            with self.subTest(master=master):
                self.assertFalse(strict_catalog_identity(master, candidate))
        self.assertTrue(
            strict_catalog_identity(
                "ACHOC.TODDYNHO 200ML", "Bebida Láctea Uht Chocolate Toddynho Caixa 200ml"
            )
        )
        self.assertTrue(strict_catalog_identity("ARROZ T-1 AENE 5KG", "ARROZ TIPO 1 AENE 5KG"))
        self.assertTrue(
            strict_catalog_identity("AGUA SANITARIA Q.BOA 1L", "AGUA SANITARIA QBOA 1L")
        )
        self.assertTrue(
            strict_catalog_identity("BEB.MISTA KAPO UVA 200ML", "BEBIDA MISTA KAPO UVA 200ML")
        )

    def test_expands_erp_abbreviations_and_removes_accents(self):
        self.assertEqual(
            normalize_description("CERV.AMSTEL LT 350ML"),
            "cerveja amstel lata 350ml",
        )
        self.assertEqual(
            normalize_description("AÇÚCAR REF.ALTO ALEGRE 1KG"), "acucar ref alto alegre 1kg"
        )

    def test_converts_mass_and_volume_to_base_units(self):
        self.assertEqual(parse_measurements("ARROZ 5KG")["amount"], Decimal("5000"))
        self.assertEqual(parse_measurements("ACHOC 1,5L")["amount"], Decimal("1500.0"))
        self.assertEqual(parse_measurements("CERVEJA 350ML")["unit"], "ml")

    def test_preserves_pack_quantity_and_multipack_measure(self):
        self.assertEqual(parse_measurements("CERV LT 350ML C/12UN")["units_per_pack"], 12)
        self.assertEqual(
            parse_measurements("3x350ml"),
            {"amount": Decimal("350"), "unit": "ml", "units_per_pack": 3},
        )

    def test_gtin_is_checked_and_normalized_to_fourteen_digits(self):
        self.assertEqual(normalize_gtin("4006381333931"), "04006381333931")
        self.assertEqual(normalize_gtin("4006381333932"), "")
        self.assertEqual(normalize_gtin("201792"), "")

    def test_search_terms_include_product_core_after_measure_removal(self):
        terms = generate_search_terms("ACHOC.TODDYNHO 200ML")
        self.assertIn("toddynho", [term.lower() for term in terms])

    def test_matching_vetoes_different_brand_measure_and_pack(self):
        master = {"description": "CERVEJA BRAHMA LATA 350ML C/12UN", "brand": "Brahma"}
        wrong_brand = {"name": "Cerveja Skol lata 350ml c/12un", "brand": "Skol"}
        wrong_measure = {"name": "Cerveja Brahma lata 473ml c/12un", "brand": "Brahma"}
        wrong_pack = {"name": "Cerveja Brahma lata 350ml", "brand": "Brahma"}
        self.assertIn("marca diferente", hard_match_veto(master, wrong_brand))
        self.assertIn("medida diferente", hard_match_veto(master, wrong_measure))
        self.assertIn("quantidade por embalagem diferente", hard_match_veto(master, wrong_pack))


class ProductImportTests(TestCase):
    def test_import_source_has_369_unique_erp_products(self):
        source = (
            Path(__file__).resolve().parents[3] / "data/imports/BUSCA_PRECO_369_Produtos_Comuns.txt"
        )
        rows = read_source(source)
        self.assertEqual(len(rows), 369)
        self.assertEqual(len({row["erp_code"] for row in rows}), 369)
        self.assertEqual(rows[0]["erp_code"], "201792")
        self.assertEqual(rows[-1]["erp_code"], "63609")


class ConnectorFixtureTests(TestCase):
    fixture_root = Path(__file__).resolve().parents[2] / "../.." / "tests/fixtures"

    def test_lider_search_pages_have_unit_specific_product_candidates(self):
        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures"
        for store_id, folder in (("1", "lider-pompeia"), ("2", "lider-herculandia")):
            content = (fixtures / folder / "search-001-201792.html").read_text(encoding="utf-8")
            parser = LiderResultParser(store_id, f"https://www.smlider.com.br/{store_id}/busca?q=x")
            parser.feed(content)
            self.assertGreaterEqual(len(parser.candidates), 1)
            toddynho = next(item for item in parser.candidates if item.external_id == "147608")
            self.assertIn("TODDYNHO 200ML", toddynho.name)
            self.assertTrue(
                toddynho.product_url.startswith(f"https://www.smlider.com.br/{store_id}/")
            )

    def test_lider_detail_state_is_bound_to_expected_model_id_and_unit(self):
        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures"
        for folder, commerce_id in (("lider-pompeia", "277596"), ("lider-herculandia", "296265")):
            content = (fixtures / folder / "product-147608.html").read_text(encoding="utf-8")
            product = _lider_product_state(content, "147608")
            self.assertIsNotNone(product)
            self.assertEqual(product["modelId"], "147608")
            self.assertEqual(product["id"], commerce_id)
            self.assertEqual(str(product["price"]), "2.99")

    def test_tauste_search_and_detail_fixtures_expose_identity_and_price(self):
        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures/tauste-marilia"
        search = (fixtures / "search-toddynho-normalized.html").read_text(encoding="utf-8")
        parser = TausteSearchParser(
            "https://tauste.com.br/marilia/catalogsearch/result/?q=Toddynho"
        )
        parser.feed(search)
        candidate = next(item for item in parser.candidates if item.external_id == "56581")
        self.assertIn("Toddynho", candidate.name)
        self.assertEqual(candidate.observed_price, Decimal("3.07"))
        detail = (fixtures / "product-56581.html").read_text(encoding="utf-8")
        state = _tauste_product_state(detail)
        self.assertEqual(state["productId"], 56581)
        self.assertEqual(state["sku"], "12114")
        self.assertEqual(state["pricing"]["regularPrice"], 3.07)
        parser = TausteDetailParser()
        parser.feed(detail)
        self.assertEqual("".join(parser.sku_parts), "12114")
        self.assertTrue(parser.has_stock)

    def test_pompeia_search_and_detail_fixtures_expose_store_sku_gtin_and_price(self):
        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures/pompeia-l02"
        search = json.loads((fixtures / "search-toddynho-897.json").read_text(encoding="utf-8"))
        result = search["return"]
        candidates = PompeiaConnector.parse_candidates(result, "Toddynho", "897")
        candidate = next(item for item in candidates if item.external_id == "201792")
        self.assertEqual(candidate.external_sku, "201792")
        self.assertEqual(candidate.external_gtin, "07894321722016")
        self.assertEqual(candidate.observed_price, Decimal("3.25"))
        self.assertEqual(candidate.evidence["barcode"], "7894321722016")

        detail = json.loads((fixtures / "detail-7894321722016.json").read_text(encoding="utf-8"))
        mapping = SimpleNamespace(
            external_id=candidate.external_id,
            external_sku=candidate.external_sku,
            external_gtin=candidate.external_gtin,
        )
        quote = PompeiaConnector.parse_quote(
            detail["return"]["product"], mapping, "7894321722016", "897"
        )
        self.assertEqual(quote.regular_price, Decimal("3.25"))
        self.assertEqual(quote.external_gtin, candidate.external_gtin)
        self.assertEqual(quote.availability, "")

    def test_legacy_pompeia_sku_resolves_barcode_then_reads_detail(self):
        from .management.commands.seed_markets import MARKETS

        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures/pompeia-l02"
        connector = PompeiaConnector()
        shop = SimpleNamespace(**MARKETS[0])
        mapping = SimpleNamespace(
            external_id="201792",
            external_sku="201792",
            external_gtin="",
            catalog_name="Toddynho",
            evidence={},
        )
        with patch.object(connector, "_verify_store"), patch.object(connector, "http") as http:
            http.post_json.return_value = (
                (fixtures / "search-toddynho-897.json").read_bytes(),
                "",
                200,
            )
            http.get.return_value = ((fixtures / "detail-7894321722016.json").read_bytes(), "", 200)
            price = connector.collect_by_key(shop, mapping)
            self.assertTrue(http.get.call_args.args[0].endswith("/productdetails/7894321722016"))
            self.assertEqual(price.evidence["barcode"], "7894321722016")
            self.assertEqual(price.regular_price, Decimal("3.25"))

    def test_confianca_search_and_detail_fixtures_expose_marilia_product_price(self):
        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures/confianca-marilia"
        search = json.loads((fixtures / "search-toddynho.json").read_text(encoding="utf-8"))
        products = [entry["item"] for entry in search["itemListElement"]]
        candidates = ConfiancaConnector.parse_candidates(
            products, "https://www.confianca.com.br/marilia/"
        )
        candidate = next(item for item in candidates if item.external_id == "208981")
        self.assertEqual(candidate.external_sku, "208981")
        self.assertIn("Toddynho Caixa 200ml", candidate.name)
        self.assertEqual(candidate.observed_price, Decimal("3.07"))
        mapping = SimpleNamespace(
            external_id=candidate.external_id,
            external_sku=candidate.external_sku,
            external_gtin=candidate.external_gtin,
        )
        detail = json.loads((fixtures / "detail-208981.json").read_text(encoding="utf-8"))
        quote = ConfiancaConnector.parse_quote(detail, mapping)
        self.assertEqual(quote.regular_price, Decimal("3.07"))
        self.assertEqual(quote.availability, "disponivel")
        self.assertEqual(quote.external_id, "208981")

    def test_atacadao_search_and_sku_fixture_are_bound_to_marilia_seller(self):
        fixtures = Path(__file__).resolve().parents[3] / "tests/fixtures/atacadao-marilia"
        region = json.loads((fixtures / "region-17507-650.json").read_text(encoding="utf-8"))
        search = json.loads((fixtures / "search-toddynho.json").read_text(encoding="utf-8"))
        detail = json.loads((fixtures / "detail-23204.json").read_text(encoding="utf-8"))
        retailer = SimpleNamespace(
            base_url="https://www.atacadao.com.br/loja/marilia",
            public_config={
                "seller": "atacadaobr630",
                "sales_channel": "1",
                "region_id": "v2.204F50363558023C62BD34905DEC53C2",
                "postal_code": "17507-650",
            },
        )
        connector = AtacadaoConnector()
        self.assertEqual(region[0]["id"], retailer.public_config["region_id"])
        self.assertEqual(region[0]["sellers"][0]["id"], retailer.public_config["seller"])
        with patch.object(
            connector,
            "_search",
            side_effect=[
                (
                    retailer.public_config,
                    search["data"]["search"],
                    search["data"]["search"]["products"]["edges"],
                ),
                (
                    retailer.public_config,
                    detail["data"]["search"],
                    detail["data"]["search"]["products"]["edges"],
                ),
            ],
        ):
            candidates = connector.search_candidates(retailer, "Toddynho Chocolate 200ml")
            candidate = next(item for item in candidates if item.external_id == "23204")
            mapping = SimpleNamespace(
                external_id=candidate.external_id,
                external_sku=candidate.external_sku,
            )
            quote = connector.collect_by_key(retailer, mapping)
        self.assertEqual(candidate.external_sku, "23204")
        self.assertEqual(candidate.observed_price, Decimal("2.99"))
        self.assertEqual(candidate.evidence["seller"], "atacadaobr630")
        self.assertTrue(candidate.product_url.startswith("https://www.atacadao.com.br/"))
        self.assertEqual(quote.regular_price, Decimal("2.99"))
        self.assertEqual(quote.quantity_offer[0]["minimum_quantity"], 3)
        self.assertEqual(quote.quantity_offer[0]["price"], "2.79")

    def test_safe_http_client_rejects_unapproved_and_non_https_urls(self):
        client = SafeHTTPClient(frozenset({"tauste.com.br"}))
        with self.assertRaises(ConnectorError):
            client.validate_url("http://tauste.com.br/marilia/")
        with self.assertRaises(ConnectorError):
            client.validate_url("https://127.0.0.1/")


class PriceSafetyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="comprador@example.test",
            password="senha-de-teste-12",
            display_name="Comprador",
        )
        self.reference = Retailer.objects.create(
            slug="pompeia-l02",
            name="Super Pompeia, Loja 02",
            network="Super Pompeia",
            unit="Loja 02",
            base_url="https://onlinesim.com.br/pompeia/",
            connector_key="pompeia",
            is_reference=True,
        )
        self.other = Retailer.objects.create(
            slug="tauste-marilia",
            name="Tauste, Marília",
            network="Tauste",
            unit="Marília",
            base_url="https://tauste.com.br/marilia/",
            connector_key="tauste",
        )
        self.product = MasterProduct.objects.create(
            erp_code="201792",
            description="ACHOC.TODDYNHO 200ML",
        )
        self.unconfirmed = Mapping.objects.create(product=self.product, retailer=self.other)

    def test_observation_requires_confirmed_mapping(self):
        observation = PriceObservation(
            mapping=self.unconfirmed,
            regular_price=Decimal("4.99"),
            status=PriceObservation.Status.SUCCESS,
        )
        with self.assertRaises(ValidationError):
            observation.full_clean()

    def test_current_price_rejects_other_mapping_or_non_success(self):
        self.unconfirmed.status = Mapping.Status.CONFIRMED
        self.unconfirmed.external_id = "56581"
        self.unconfirmed.save()
        observation = PriceObservation.objects.create(
            mapping=self.unconfirmed,
            regular_price=Decimal("4.99"),
            status=PriceObservation.Status.SUCCESS,
        )
        current = CurrentPrice(mapping=self.unconfirmed, observation=observation)
        current.full_clean()
        self.unconfirmed.status = Mapping.Status.DIVERGENT
        self.unconfirmed.save()
        with self.assertRaises(ValidationError):
            current.full_clean()

    def _confirmed_run(self):
        self.other.verified = True
        self.other.save(update_fields=["verified"])
        product_list = ProductList.objects.create(name="Lista worker")
        ListItem.objects.create(product_list=product_list, product=self.product)
        self.unconfirmed.status = Mapping.Status.CONFIRMED
        self.unconfirmed.external_id = "56581"
        self.unconfirmed.product_url = "https://tauste.com.br/marilia/produto-56581.html"
        self.unconfirmed.catalog_name = "Bebida Láctea Toddynho Chocolate 200ml"
        self.unconfirmed.save()
        return create_collection_run(product_list=product_list, kind="lista")

    def test_discovery_saves_candidate_evidence_for_later_direct_collection(self):
        self.other.verified = True
        self.other.save(update_fields=["verified"])
        product_list = ProductList.objects.create(name="Lista descoberta")
        ListItem.objects.create(product_list=product_list, product=self.product)
        create_discovery_run(product_list=product_list)
        candidate = Candidate(
            external_id="sku-201792",
            external_sku="sku-201792",
            external_gtin="",
            name="ACHOCOLATADO TODDYNHO 200ML",
            brand="",
            measure="",
            product_url="",
            observed_price=Decimal("3.25"),
            evidence={"source": "fixture", "store_key": "201792"},
        )
        quote = PriceQuote(
            candidate.external_id,
            candidate.external_sku,
            "",
            candidate.name,
            "",
            "",
            Decimal("3.19"),
            None,
            None,
            "unidade",
            "disponivel",
            "",
        )
        connector = SimpleNamespace(
            search_candidates=lambda retailer, term, limit: [candidate],
            collect_by_key=lambda retailer, mapping: quote,
        )
        with patch("pricing.worker.get_connector", return_value=connector):
            self.assertTrue(process_one_job())
            self.assertTrue(process_one_job())
            while process_one_job():
                pass
        self.assertEqual(CurrentPrice.objects.get().observation.regular_price, Decimal("3.19"))
        record = MappingCandidate.objects.get(product=self.product, retailer=self.other)
        self.assertEqual(record.evidence, candidate.evidence)

    def test_discovery_refreshes_a_candidates_latest_search_price(self):
        self.other.verified = True
        self.other.save(update_fields=["verified"])
        product_list = ProductList.objects.create(name="Lista atualizada")
        ListItem.objects.create(product_list=product_list, product=self.product)
        create_discovery_run(product_list=product_list)
        first = Candidate(
            external_id="sku-201792",
            external_sku="sku-201792",
            external_gtin="",
            name="BEBIDA TODDYNHO 200ML",
            brand="",
            measure="",
            product_url="",
            observed_price=Decimal("3.25"),
            evidence={"source": "fixture", "price": "3.25"},
        )
        connector = SimpleNamespace(search_candidates=lambda retailer, term, limit: [first])
        with patch("pricing.worker.get_connector", return_value=connector):
            while process_one_job():
                pass

        create_discovery_run(product_list=product_list)
        latest = Candidate(
            external_id="sku-201792",
            external_sku="sku-201792",
            external_gtin="",
            name="BEBIDA TODDYNHO 200ML",
            brand="",
            measure="",
            product_url="",
            observed_price=Decimal("3.49"),
            evidence={"source": "fixture", "price": "3.49"},
        )
        connector = SimpleNamespace(search_candidates=lambda retailer, term, limit: [latest])
        with patch("pricing.worker.get_connector", return_value=connector):
            while process_one_job():
                pass

        record = MappingCandidate.objects.get(product=self.product, retailer=self.other)
        self.assertEqual(record.observed_price, Decimal("3.49"))
        self.assertEqual(record.evidence, latest.evidence)

    def test_schedule_recovers_latest_slot_at_restart(self):
        from datetime import datetime

        from .management.commands.daily_scheduler import DEFAULT, latest_slot

        at = datetime(2026, 12, 15, 2)
        self.assertEqual(latest_slot(at, DEFAULT), (datetime(2026, 12, 14, 23), "discover"))
        self.assertEqual(latest_slot(at.replace(hour=11), DEFAULT)[1], "prices")
        self.assertEqual(latest_slot(at.replace(hour=8), DEFAULT)[1], "retry")
        self.assertEqual(latest_slot(at.replace(hour=5), DEFAULT)[1], "full")

    def test_trusted_catalog_example_cannot_propagate_from_unverified_prediction(self):
        from .auto_mapping import identity_rule

        master = "achocolatado toddynho chocolate"
        label = "achocolatado toddynho chocolate po"
        item = Mapping.objects.create(
            product=self.product,
            retailer=self.reference,
            external_id="123",
            catalog_name=label,
            status=Mapping.Status.CONFIRMED,
            method=Mapping.Method.AUTOMATIC,
        )
        self.assertIsNone(identity_rule(self.unconfirmed, master, label, False))
        item.method = Mapping.Method.MANUAL
        item.save()
        self.assertEqual(identity_rule(self.unconfirmed, master, label, False), "catalogo_validado")
        self.assertIsNone(identity_rule(self.unconfirmed, master, label + " zero", False))

    def test_barcode_cannot_override_variant_or_pack(self):
        from .auto_mapping import assess_candidate

        ProductEAN.objects.create(product=self.product, gtin14="4006381333931")
        item = MappingCandidate(
            product=self.product,
            retailer=self.other,
            external_id="42",
            external_gtin="04006381333931",
            name="Achocolatado Toddynho 200ml",
        )
        self.assertEqual(assess_candidate(self.unconfirmed, item)["rule"], "gtin")
        for label in [
            "Achocolatado Toddynho Zero 200ml",
            "Achocolatado Toddynho 200ml c/6un",
            "Achocolatado Toddynho 400ml",
        ]:
            item.name = label
            self.assertIsNone(assess_candidate(self.unconfirmed, item))
        item.name = self.product.description
        item.external_gtin = "07894321722016"
        self.assertIsNone(assess_candidate(self.unconfirmed, item))

    def test_reopens_only_automatic_absences_and_retries_empty_search(self):
        from datetime import timedelta

        from django.utils import timezone

        from .worker import schedule_daily_collection

        self.other.verified = True
        self.other.save()
        ListItem.objects.create(
            product_list=ProductList.objects.create(name="Agenda"), product=self.product
        )
        self.unconfirmed.status = Mapping.Status.NOT_SOLD
        self.unconfirmed.evidence = {"determined_automatically": True}
        self.unconfirmed.save()
        Mapping.objects.create(
            product=self.product, retailer=self.reference, status=Mapping.Status.NOT_SOLD
        )
        now = timezone.localtime()
        run = schedule_daily_collection(now)
        self.assertEqual(run.jobs.count(), 1)
        self.assertEqual(schedule_daily_collection(now).pk, run.pk)
        with patch("pricing.worker.get_connector") as mock:
            mock.return_value.search_candidates.return_value = []
            while process_one_job():
                pass
        self.unconfirmed.refresh_from_db()
        self.assertEqual(self.unconfirmed.status, Mapping.Status.UNRESOLVED)
        self.assertEqual(schedule_daily_collection(now + timedelta(hours=1)).jobs.count(), 1)

    def test_unstable_price_retried_without_replacing_previous(self):
        from dataclasses import replace

        self._confirmed_run()
        old = PriceObservation.objects.create(
            mapping=self.unconfirmed,
            regular_price=Decimal("3.00"),
            status=PriceObservation.Status.SUCCESS,
        )
        CurrentPrice.objects.create(mapping=self.unconfirmed, observation=old)
        quote = PriceQuote(
            "56581",
            "",
            "",
            self.unconfirmed.catalog_name,
            "",
            "",
            Decimal("8.00"),
            None,
            None,
            "unidade",
            "disponivel",
            "",
        )
        with patch("pricing.worker.get_connector") as mock:
            mock.return_value.collect_by_key.side_effect = [
                quote,
                replace(quote, regular_price=Decimal("2.99")),
            ]
            process_one_job()
        self.assertEqual(CurrentPrice.objects.get().observation_id, old.pk)
        self.assertEqual(CollectionJob.objects.get().status, CollectionJob.Status.RETRY)

    def test_worker_writes_current_price_only_from_confirmed_direct_mapping(self):
        self._confirmed_run()
        quote = PriceQuote(
            external_id="56581",
            external_sku="12114",
            external_gtin="",
            name="Bebida Láctea Toddynho Chocolate 200ml",
            brand="Toddynho",
            measure="200ml",
            regular_price=Decimal("3.07"),
            promotional_price=None,
            club_price=None,
            sale_unit="unidade",
            availability="disponivel",
            product_url="https://tauste.com.br/marilia/produto-56581.html",
        )
        connector = SimpleNamespace(collect_by_key=lambda retailer, mapping: quote)
        with patch("pricing.worker.get_connector", return_value=connector):
            self.assertTrue(process_one_job())
        self.assertEqual(
            PriceObservation.objects.filter(status=PriceObservation.Status.SUCCESS).count(), 1
        )
        self.assertEqual(self.unconfirmed.current_price.observation.regular_price, Decimal("3.07"))

    def test_worker_clears_price_when_collected_product_diverges(self):
        self._confirmed_run()
        old = PriceObservation.objects.create(
            mapping=self.unconfirmed,
            regular_price=Decimal("3.07"),
            status=PriceObservation.Status.SUCCESS,
        )
        CurrentPrice.objects.create(mapping=self.unconfirmed, observation=old)
        quote = PriceQuote(
            external_id="56581",
            external_sku="12114",
            external_gtin="",
            name="Bebida Láctea Toddynho Chocolate 1L",
            brand="Toddynho",
            measure="1L",
            regular_price=Decimal("9.99"),
            promotional_price=None,
            club_price=None,
            sale_unit="unidade",
            availability="disponivel",
            product_url="https://tauste.com.br/marilia/produto-56581.html",
        )
        connector = SimpleNamespace(collect_by_key=lambda retailer, mapping: quote)
        with patch("pricing.worker.get_connector", return_value=connector):
            self.assertTrue(process_one_job())
        self.unconfirmed.refresh_from_db()
        self.assertEqual(self.unconfirmed.status, Mapping.Status.DIVERGENT)
        self.assertFalse(CurrentPrice.objects.filter(mapping=self.unconfirmed).exists())
        self.assertEqual(self.unconfirmed.jobs.first().status, "concluido")


class AuthenticationTests(TestCase):
    def test_authentication_uses_persistent_session_cookie(self):
        user = User.objects.create_user(
            email="programador@example.test",
            password="senha-segura-1234",
            display_name="Programador",
            role=User.Role.PROGRAMMER,
        )
        client = APIClient(enforce_csrf_checks=True)
        client.get("/api/v1/auth/csrf/")
        token = client.cookies["csrftoken"].value
        response = client.post(
            "/api/v1/auth/login/",
            {"email": user.email, "password": "senha-segura-1234", "remember": True},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(client.cookies["sessionid"]["httponly"])
        self.assertEqual(response.data["user"]["role"], User.Role.PROGRAMMER)


class AutomationIntegrationTests(TestCase):
    def test_model_only_selects_existing_words(self):
        from .generative import _generate, extra_term

        _generate.cache_clear()
        with (
            patch.dict("os.environ", BUSCA_LLM_URL="http://inference/test"),
            patch("pricing.generative.httpx.post") as post,
        ):
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": "Cerveja Heineken Pale Ale 350ml"}}]
            }
            self.assertEqual(extra_term("CERV. HEINEKEN 350ML", []), "cerveja heineken")
            self.assertEqual(extra_term("CERV. HEINEKEN 350ML", ["cerveja heineken"]), "")
            self.assertEqual(post.call_count, 1)

    def test_browser_does_not_retry_blocked_request(self):
        from .connectors.base import AccessLimited
        from .connectors.retailers import LiderConnector

        connector = LiderConnector()
        with (
            patch.object(connector.http, "get", side_effect=AccessLimited(405, "Método negado")),
            patch("pricing.connectors.retailers.render") as browser,
        ):
            with self.assertRaises(AccessLimited):
                connector.search_candidates(
                    SimpleNamespace(public_config={"store_path": "/1"}), "leite"
                )
            browser.assert_not_called()

    def test_tauste_snapshot_validation_and_direct_read(self):
        from datetime import timedelta
        from tempfile import TemporaryDirectory

        from django.utils import timezone

        from .connectors.base import FormatChanged
        from .connectors.retailers import get_connector
        from .connectors.tauste_feed import FeedUnavailable

        now = timezone.now()
        shop = SimpleNamespace(slug="tauste-marilia")
        row = {
            "id": "42",
            "sku": "123",
            "name": "Leite Integral 1L",
            "unit": "unidade",
            "regular_price": "4.59",
            "available": True,
        }
        data = {"store": shop.slug, "observed_at": now.isoformat(), "products": [row]}
        with TemporaryDirectory() as folder:
            file = Path(folder) / "store.json"
            with patch.dict("os.environ", TAUSTE_FEED=str(file)):
                connector = get_connector("tauste")
                with self.assertRaises(FeedUnavailable):
                    connector.search_candidates(shop, "leite")
                file.write_text(json.dumps(data))
                item = connector.search_candidates(shop, "leite")[0]
                self.assertIsNone(item.observed_price)
                self.assertEqual(
                    connector.collect_by_key(shop, item).regular_price, Decimal("4.59")
                )
                for change in (
                    {"store": "outra"},
                    {"products": [row, row]},
                    {"observed_at": (now - timedelta(days=3)).isoformat()},
                    {"products": [{**row, "regular_price": "NaN"}]},
                ):
                    file.write_text(json.dumps({**data, **change}))
                    with self.assertRaises(FormatChanged):
                        connector.collect_by_key(shop, item)


class CommercialTests(TestCase):
    def setUp(self):
        self.actor = User.objects.create_user(
            email="dashboard@example.test", password="senha-de-teste-12", display_name="Teste"
        )
        self.api = APIClient()
        self.api.force_authenticate(self.actor)
        self.group = ProductList.objects.create(name="Comercial")
        self.item = MasterProduct.objects.create(erp_code="123", description="Leite 1L")
        ListItem.objects.create(product_list=self.group, product=self.item)
        self.base = f"/api/v1/listas/{self.group.pk}/"
        self.shop = Retailer.objects.create(
            name="Casa", slug="casa", is_reference=True, verified=True
        )
        self.other = Retailer.objects.create(name="Outra", slug="outra", verified=True)
        self.insert(self.shop, "11.00", "unidade")

    def insert(self, shop, price, unit):
        m = Mapping.objects.create(
            product=self.item,
            retailer=shop,
            status=Mapping.Status.CONFIRMED,
            external_id="42",
            catalog_name=self.item.description,
        )
        o = PriceObservation.objects.create(
            mapping=m,
            regular_price=Decimal(price),
            status=PriceObservation.Status.SUCCESS,
            availability="disponivel",
            sale_unit=unit,
            catalog_name=self.item.description,
        )
        CurrentPrice.objects.create(mapping=m, observation=o)
        return o

    def row(self):
        return self.api.get(self.base + "comparacao/").data["results"][0]

    def test_comparison_needs_reference_and_same_unit(self):
        self.assertEqual(self.row()["state"], "sem_par")
        obs = self.insert(self.other, "10.00", "kg")
        self.assertNotEqual(self.row()["state"], "comparavel")
        obs.sale_unit = "un"
        obs.save()
        row = self.row()
        self.assertEqual(row["state"], "comparavel")
        other = next(c for c in row["cells"] if c["difference"] is not None)
        self.assertEqual(other["difference_percent"], Decimal("10"))
        self.assertEqual(other["difference"], Decimal("1"))
        obs.regular_price = Decimal(11)
        obs.save()
        self.assertEqual(
            next(c["difference"] for c in self.row()["cells"] if c["difference"] is not None), 0
        )

    def test_report_archive_and_series(self):
        from io import BytesIO

        from django.utils import timezone
        from openpyxl import load_workbook

        from .reports import archive_reports

        self.insert(self.other, "10.00", "un")
        for _ in range(2):
            archive_reports(timezone.localdate())
        result = self.api.get(self.base + "historico/").data
        self.assertEqual(len(result["points"]), 2)
        self.assertEqual(len(result["archives"]), 1)
        resp = self.api.get("/api/v1/relatorios/" + str(result["archives"][0]["id"]) + "/")
        sheet = load_workbook(BytesIO(resp.content)).active
        self.assertEqual(sheet["A1"].value, "ERP")
        self.assertEqual(sheet["I2"].data_type, "n")
        self.assertEqual(sheet.max_row, 3)

    def test_settings_require_role_and_complete_cycle(self):
        url = "/api/v1/operacao/agenda/"
        payload = {"slots": [{"time": "04:10", "mode": "full"}]}
        self.assertEqual(self.api.post(url, payload, format="json").status_code, 403)
        self.actor.role = User.Role.ADMIN
        self.assertEqual(self.api.post(url, {"slots": []}, format="json").status_code, 400)
        self.assertEqual(self.api.post(url, payload, format="json").status_code, 200)
        self.assertEqual(self.api.get("/api/v1/operacao/").data["slots"], payload["slots"])
        for _ in range(2):
            self.assertEqual(
                self.api.post(f"/api/v1/operacao/testar/{self.shop.pk}/").status_code, 200
            )
        self.assertEqual(CollectionJob.objects.count(), 1)

    def test_metadata_import_is_atomic(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.actor.role = User.Role.ADMIN

        def upload(lines):
            return self.api.post(
                "/api/v1/operacao/catalogo/",
                {"file": SimpleUploadedFile("a.csv", ("erp;ean;categoria\n" + lines).encode())},
            )

        self.assertEqual(upload("123;4006381333931;Teste\n999;123;Erro").status_code, 400)
        self.assertFalse(ProductEAN.objects.exists())
        self.assertEqual(upload("123;4006381333931;Leites").status_code, 200)
        self.assertEqual(self.row()["product"]["category"], "Leites")
