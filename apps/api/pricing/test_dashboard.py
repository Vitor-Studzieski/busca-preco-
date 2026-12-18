from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.utils import timezone

from .dashboard import dashboard_summary


def test_dashboard_separates_current_exact_similar_and_missing():
    now = timezone.now()
    shop = SimpleNamespace(pk=1, is_reference=False, connector_key="test")
    observation = SimpleNamespace(observed_at=now)
    base = {"retailer": shop, "difference": None, "state": "pendente_mapeamento"}
    rows = [
        {"cells": [{**base, "state": "comparavel", "current_price": observation, "difference": 1}]},
        {
            "cells": [
                {
                    **base,
                    "correlacao_auditada": {
                        "consultado_em": (now - timedelta(hours=1)).isoformat()
                    },
                }
            ]
        },
        {"cells": [{**base, "state": "estoque_desconhecido", "current_price": observation}]},
        {"cells": [base]},
    ]
    summary = dashboard_summary(rows, [shop], now=now)
    assert summary["comparable_products"] == 1
    assert summary["markets"] == [
        {
            "retailer_id": 1,
            "total": 4,
            "exact": 2,
            "similar": 1,
            "unknown_stock": 1,
            "pending": 1,
            "last_observed_at": now,
            "source_available": True,
        }
    ]


def test_indicative_comparison_requires_matching_units():
    reference = SimpleNamespace(pk=1, is_reference=True, name="Pompeia", connector_key="test")
    other = SimpleNamespace(pk=2, is_reference=False, name="Mercado", connector_key="test")
    product = SimpleNamespace(pk=3, description="Leite")
    own = SimpleNamespace(
        regular_price=Decimal("12"), sale_unit="unidade", observed_at=timezone.now()
    )
    peer = SimpleNamespace(regular_price=Decimal("10"), sale_unit="un", observed_at=timezone.now())
    cells = [
        {
            "retailer": reference,
            "state": "estoque_desconhecido",
            "current_price": own,
            "difference": None,
        },
        {"retailer": other, "state": "comparavel", "current_price": peer, "difference": None},
    ]
    result = dashboard_summary([{"product": product, "cells": cells}], [reference, other])
    assert result["indicative_products"] == 1
    assert result["indicative_opportunities"][0]["difference_percent"] == "20.00"
    peer.sale_unit = "kg"
    assert (
        dashboard_summary([{"product": product, "cells": cells}], [reference, other])[
            "indicative_products"
        ]
        == 0
    )
