import json
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from .decision_policy import arbitrate, default_preference
from .models import (
    CollectionJob,
    CollectionRun,
    CurrentPrice,
    Mapping,
    MasterProduct,
    PriceObservation,
    Retailer,
)
from .product_specs import compare_specs, specification, versions
from .queue_policy import stamp_run
from .special_categories import category_policy, coverage_denominator
from .worker import preserve_confirmed


class ResolutionTests(TestCase):
    @patch("pricing.auto_mapping._safe_llm_semantic_match", return_value=True)
    def test_confirmation_rounds_score(self, safe_match):
        from .auto_mapping import confirm_automatically
        from .models import MappingCandidate

        product = MasterProduct.objects.create(erp_code="score-round", description="Arroz 1kg")
        market = Retailer.objects.create(slug="score-round", name="Teste")
        mapping = Mapping.objects.create(product=product, retailer=market)
        candidate = MappingCandidate.objects.create(
            product=product, retailer=market, external_id="1", name="Arroz 1kg"
        )
        self.assertTrue(
            confirm_automatically(
                mapping,
                candidate,
                assessment={"name_score": "98.33333333333333", "gtin": "", "rule": "teste"},
            )
        )
        self.assertEqual(mapping.score, Decimal("98.33"))

    def test_exact_identity_without_separate_brand_requires_matching_measure(self):
        from types import SimpleNamespace

        from .catalog_engine import evaluate, normalize_name

        product = MasterProduct.objects.create(
            erp_code="identity-no-brand", description="ARROZ BRANCO 1KG"
        )
        for name, expected in [("ARROZ BRANCO 1KG", True), ("ARROZ BRANCO 2KG", False)]:
            normalized = normalize_name(name)
            item = SimpleNamespace(
                name=name,
                brand="",
                external_gtin="",
                measure_value=normalized.measure_value,
                measure_unit=normalized.measure_unit,
                pack_quantity=normalized.pack_quantity,
                evidence={},
            )
            self.assertEqual(evaluate(product, item)["complete"], expected)

    def test_measure_and_abbreviation_equivalences(self):
        cases = [
            ("REFRIG.SPRITE S/ACUCAR 2L", "refrigerante sprite sem acucar 2 litros"),
            ("MOLHO TOM.FUGINI TRAD.SC 300G", "MOLHO TOMATE FUGINI TRADICIONAL SACHE 300G"),
        ]
        for left, right in cases:
            a, b = specification(left), specification(right)
            self.assertEqual(a.total_measure, b.total_measure)
        self.assertEqual(specification(cases[0][0]).variant, specification(cases[0][1]).variant)
        self.assertEqual(specification(cases[1][0]).package, specification(cases[1][1]).package)

    def test_sizes_packs_and_variants(self):
        for left, right in [
            ("MILHO FUGINI SC 170G", "MILHO FUGINI SC 200G"),
            ("REFRESCO MID MARACUJA 20G", "REFRESCO MID MARACUJA 25G"),
            ("CERV HEINEKEN L.NECK 330ML", "CERVEJA HEINEKEN 00 330ML"),
            ("COCA PET 200ML C/12UN", "COCA PET 200ML"),
        ]:
            a, b = specification(left), specification(right)
            verdict = compare_specs(a, b)
            self.assertTrue(
                any(v == "conflitante" for v in verdict.values())
                or a.package != b.package
                or a.variant != b.variant
            )
        self.assertLess(default_preference("AGUA CRYSTAL 500ML", "AGUA CRYSTAL COM GAS 500ML"), 0)
        self.assertEqual(default_preference("AGUA CRYSTAL 500ML", "AGUA CRYSTAL SEM GAS 500ML"), 0)
        self.assertLess(default_preference("COCA 200ML", "COCA ZERO 200ML"), 0)
        self.assertEqual(
            category_policy("ROT.MARMITEX 27 550G")["estado"], "sem_equivalente_provavel"
        )
        self.assertEqual(coverage_denominator(369, 3), {"total": 369, "elegivel": 366})

    def test_versions_and_preservation(self):
        product = MasterProduct.objects.create(erp_code="v2", description="Leite 1L")
        market = Retailer.objects.create(slug="teste", name="Teste")
        mapping = Mapping.objects.create(
            product=product, retailer=market, status="confirmado", external_id="test"
        )
        obs = PriceObservation.objects.create(mapping=mapping, regular_price=Decimal("4.50"))
        CurrentPrice.objects.create(mapping=mapping, observation=obs)
        run = CollectionRun.objects.create(kind="global")
        stamp_run(run)
        self.assertEqual(run.totals["versions"], versions())
        job = CollectionJob.objects.create(
            run=run,
            product=product,
            retailer=market,
            mapping=mapping,
            kind="coletar",
            idempotency_key="test-v2",
        )
        self.assertTrue(preserve_confirmed(mapping, "comparador", job))
        mapping.refresh_from_db()
        self.assertEqual(mapping.status, "confirmado")
        self.assertTrue(CurrentPrice.objects.filter(mapping=mapping).exists())

    @patch("pricing.decision_policy.httpx.post")
    def test_llm_cannot_confirm_without_rules(self, post):
        post.return_value.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "escolha_id": "1",
                                "motivo_curto": "similar",
                                "atributos_decisivos": [],
                            }
                        )
                    }
                }
            ]
        }
        result = arbitrate(
            "http://localhost",
            "llama",
            {"name": "Leite 1L", "brand": "A"},
            [{"id": "1", "name": "Leite 1L", "brand": "A", "rules_approved": False}],
        )
        self.assertFalse(result["automatico"])

    def test_structured_identity_requires_rule_approval(self):
        from types import SimpleNamespace

        from .auto_mapping import structured_assessment, structured_snapshot_matches
        from .product_specs import identity_tokens

        self.assertEqual(
            identity_tokens("MOLHO TOM.FUGINI TRAD.SC 300G"),
            identity_tokens("MOLHO TOMATE FUGINI TRADICIONAL 300G"),
        )
        self.assertEqual(
            identity_tokens("REFRIG.COCA PET 200ML"),
            identity_tokens("REFRIGERANTE COCA COLA PET 200ML"),
        )
        self.assertEqual(
            identity_tokens("BEB.LACT.CAROLINA MORANGO 510G"),
            identity_tokens("BEBIDA LACTEA CAROLINA MORANGO 510G"),
        )
        product = MasterProduct.objects.create(erp_code="v2-structured", description="Leite 1L")
        market = Retailer.objects.create(slug="v2-structured", name="Teste")
        mapping = Mapping.objects.create(product=product, retailer=market)
        candidate = SimpleNamespace(
            product_id=product.pk,
            retailer_id=market.pk,
            dismissed=False,
            generated_at=__import__("django.utils.timezone", fromlist=["now"]).now(),
            evidence={},
            external_gtin="",
            name="Leite 1L",
        )
        evaluation = {"vetoes": [], "complete": True, "score": 98, "spec_verdicts": {}}
        self.assertIsNone(structured_assessment(mapping, candidate, evaluation, "C"))
        self.assertTrue(structured_assessment(mapping, candidate, evaluation, "B")["structured_v2"])
        mapping.evidence = {
            "auto_match": {
                "structured_v2": True,
                "catalog_name": "Leite 1L",
                "catalog_brand": "Marca",
                "catalog_measure": "1L",
            }
        }
        self.assertTrue(structured_snapshot_matches(mapping, "Leite 1L", "Marca", "1L"))
        self.assertFalse(structured_snapshot_matches(mapping, "Leite 2L", "Marca", "2L"))
