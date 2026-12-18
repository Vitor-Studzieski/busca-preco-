from decimal import Decimal

from pricing.management.commands.recuperar_precos_v3 import compatible, exact_identity
from pricing.normalization import parse_measurements


def test_count_and_multipack():
    assert parse_measurements("ESPONJA ACO ASSOLAN 8UN") == {
        "amount": Decimal(8),
        "unit": "un",
        "units_per_pack": 1,
    }
    assert parse_measurements("ESPONJA ACO ASSOLAN C 8UN") == parse_measurements("8UN")
    assert parse_measurements("12 x 350 ml") == {
        "amount": Decimal(350),
        "unit": "ml",
        "units_per_pack": 12,
    }
    assert parse_measurements("500g")["amount"] == Decimal(500)
    assert parse_measurements("1kg")["amount"] == Decimal(1000)


def test_reject_unrelated_products():
    for master, wrong in [
        ("Laranja pera kg", "Alho sem pele kg"),
        ("Costela suína kg", "Costela bovina kg"),
        ("Café torrado e moído 500 g", "Cevada torrada e moída 500 g"),
        ("LEITE TP ITAMBE INTEG.1L", "Leite em Pó Itambé Integral 380g"),
        ("LEITE TP HERCULES INTEG.1L", "LEITE HERCULES PASTEURIZADO INTEGRAL 1L"),
        ("AGUA MIN.CRYSTAL C/GAS 1,5L", "Água Mineral Cristal Select Sem Gás 1,5l"),
    ]:
        assert not compatible(master, wrong)
        assert not exact_identity(master, wrong)


def test_milk_abbreviations():
    assert exact_identity("LEITE TP HERCULES INTEG.1L", "LEITE LV HERCULES INTEGRAL 1L")


def test_fresh_evidence_requires_store_identity_and_timestamp():
    from datetime import timedelta
    from types import SimpleNamespace

    from django.utils import timezone

    from pricing.comparison import fresh_audited_correlation, fresh_unavailable_stock_offer

    now = timezone.now()
    retailer = SimpleNamespace(slug="loja")
    offer = {
        "tipo": "correlato",
        "preco": "3.50",
        "id_externo": "12",
        "filial": "loja",
        "consultado_em": now.isoformat(),
        "correspondencia_validada": True,
    }
    assert fresh_audited_correlation(offer, retailer, now=now) == offer
    assert fresh_audited_correlation({**offer, "filial": "outra"}, retailer, now=now) is None
    assert (
        fresh_audited_correlation({**offer, "correspondencia_validada": False}, retailer, now=now)
        is None
    )
    assert (
        fresh_audited_correlation(
            {**offer, "consultado_em": (now - timedelta(days=10)).isoformat()}, retailer, now=now
        )
        is None
    )
    unknown = {**offer, "tipo": "exato", "estoque": ""}
    assert fresh_unavailable_stock_offer(unknown, retailer, now=now) == unknown
    assert (
        fresh_unavailable_stock_offer({**unknown, "estoque": "disponivel"}, retailer, now=now)
        is None
    )


def test_tauste_without_authorized_feed_is_not_current(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from pricing.comparison import retailer_source_available

    monkeypatch.setenv("TAUSTE_FEED", str(tmp_path / "ausente.json"))
    assert not retailer_source_available(SimpleNamespace(connector_key="tauste"))
    assert retailer_source_available(SimpleNamespace(connector_key="lider"))


def test_named_confectionery_is_not_a_generic_substitute():
    assert not compatible("BOMBOM LACTA OURO BRANCO UN", "BOMBOM GAROTO UN")
    assert not compatible("FLV MORANGO BDJ 200G", "IOG FRIMESA MORANGO BDJ 540G")
    assert not compatible("REFRIG.COCA ZERO 600ML", "Refrigerante Sprite Zero Açúcar 600ml")
