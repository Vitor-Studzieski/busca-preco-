from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone

from .auto_mapping import (
    find_exact_priced_candidate,
    find_unique_candidate,
    semantic_candidate_evidence,
    strict_catalog_identity,
)
from .comparison import _verified_catalog_name
from .models import Mapping, MappingCandidate, MasterProduct, Retailer


@pytest.mark.django_db
def test_examples_and_multiple_listings():
    product = MasterProduct.objects.create(erp_code="TEST01", description="ACHOC.TODDYNHO 200ML")
    market = Retailer.objects.create(name="Teste", slug="teste", connector_key="pompeia")
    mapping = Mapping.objects.create(product=product, retailer=market)

    def candidate(name, key):
        return MappingCandidate.objects.create(
            product=product,
            retailer=market,
            name=name,
            external_id=key,
            score=Decimal("90"),
            generated_at=timezone.now(),
        )

    correct = candidate("ACHOCOLATADO TODDYNHO 200 ML", "1")
    wrong = candidate("TODDYNHO LEVINHO 200 ML", "2")
    assert strict_catalog_identity(product.description, correct.name)
    assert not strict_catalog_identity(product.description, wrong.name)
    assert strict_catalog_identity(product.description, "BEB LACTEA TODDYNHO 200ML TRADICIONAL")
    assert not strict_catalog_identity(product.description, "BEB LACTEA TODDYNHO 200ML LEVINHO")
    assert not strict_catalog_identity(product.description, "BEB LACTEA TODDYNHO MORANGO 200ML")
    assert not strict_catalog_identity(product.description, "BEB LACTEA TODDYNHO 1L TRADICIONAL")
    assert strict_catalog_identity("DROPS HALLS E.FORTE 27,5G", "Bala Halls Extra Forte 27,5g")
    assert not strict_catalog_identity("FLV MORANGO BDJ 200G", "Flan Nestlé Morango 200g")
    assert not strict_catalog_identity(
        "FAR.TRIGO GLOBO 1KG", "Farinha de Trigo Globo com Fermento 1kg"
    )
    assert strict_catalog_identity(
        "AZEITE GALLO E.VIRGEM VD 500ML", "Azeite de Oliva Gallo Extra Virgem Vidro 500ml"
    )
    assert strict_catalog_identity(
        "REFRIG.GUARANA ANT.ZERO 200ML", "Refrigerante Guaraná Antarctica Zero PET 200ml"
    )
    assert not strict_catalog_identity(
        "REFRIG.GUARANA ANT 200ML", "Refrigerante Guaraná Antarctica Zero PET 200ml"
    )
    assert not strict_catalog_identity("REFRIG.COCA 2L", "Pack Refrigerante Coca 2L + Sprite 2L")
    assert not strict_catalog_identity("REFRIG.COCA VD 2L", "Refrigerante Coca PET 2L")
    assert semantic_candidate_evidence(mapping, wrong) is None
    eggs = MasterProduct.objects.create(
        erp_code="TEST02", description="OVOS KAKIMOTO BRANCO GRANDE C/20"
    )
    egg_mapping = Mapping.objects.create(product=eggs, retailer=market)
    bouquet = MappingCandidate.objects.create(
        product=eggs,
        retailer=market,
        name="Buque de Bombom Ouro Branco com 20",
        external_id="4",
    )
    assert semantic_candidate_evidence(egg_mapping, bouquet) is None
    assert not _verified_catalog_name(egg_mapping, bouquet.name)
    water = MasterProduct.objects.create(erp_code="TEST03", description="AGUA MIN.CRYSTAL 500ML")
    water_mapping = Mapping.objects.create(product=water, retailer=market)
    mouthwash = MappingCandidate.objects.create(
        product=water,
        retailer=market,
        name="ENXAG BUCAL JADEPRO CRYSTAL ICE 500ML",
        external_id="5",
    )
    assert semantic_candidate_evidence(water_mapping, mouthwash) is None
    match, count = find_unique_candidate(mapping, [correct, wrong])
    assert match[0] == correct and count == 1
    duplicate = candidate("ACHOCOLATADO TODDYNHO 200 ML", "3")
    with patch(
        "pricing.auto_mapping.assess_candidate", return_value={"rule": "nome", "name_score": "90"}
    ):
        match, count = find_unique_candidate(mapping, [correct, duplicate])
    assert match is None and count == 2

    for record in (correct, duplicate):
        record.observed_price = Decimal("3.50")
    assert find_exact_priced_candidate(mapping, [correct]) == correct
    assert find_exact_priced_candidate(mapping, [correct, duplicate]) is None


@pytest.mark.django_db
def test_catalog_selection_rejects_ambiguous_listings():
    from .catalog_engine import index_candidate, match_product
    from .connectors import Candidate

    product = MasterProduct.objects.create(
        erp_code="TEST04", description="ACHOC.TODDYNHO 200ML", brand="Toddynho"
    )
    market = Retailer.objects.create(name="Teste", slug="teste", connector_key="pompeia")
    for key in ("1", "2"):
        index_candidate(
            market, Candidate(key, key, "", "ACHOCOLATADO TODDYNHO 200 ML", "Toddynho", "", "")
        )
    assert match_product(product, market)[0] == "C"
