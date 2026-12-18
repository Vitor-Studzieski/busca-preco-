"""Resolve the sale unit of weighed Líder search results from product details."""

import logging

from django.utils import timezone

from .auto_mapping import _explicit_sale_unit, _name_match_text, identity_rule
from .connectors.base import ConnectorError
from .normalization import parse_measurements

logger = logging.getLogger(__name__)


def resolve_lider_weighted_candidates(mapping, candidates, connector):
    if mapping.retailer.connector_key != "lider":
        return
    description = mapping.product.description
    if parse_measurements(description)["amount"] is not None:
        return
    if _explicit_sale_unit(description) != "kg" and not description.upper().startswith("FLV "):
        return

    master_name = _name_match_text(description)
    checked = 0
    for candidate in sorted(candidates, key=lambda c: c.score, reverse=True):
        candidate_name = _name_match_text(candidate.name)
        weight_note = "adicione" in candidate.name.lower()
        missing_unit = (
            not _explicit_sale_unit(candidate.name)
            and parse_measurements(candidate.name)["amount"] is None
            and set(master_name.split()) - {"kg"} == set(candidate_name.split()) - {"kg"}
        )
        if (
            candidate.dismissed
            or not (weight_note or missing_unit)
            or candidate.evidence.get("sale_unit")
            or not identity_rule(mapping, master_name, candidate_name, False)
        ):
            continue
        if checked >= 3:
            break
        checked += 1
        try:
            detail = connector.candidate_from_url(mapping.retailer, candidate.product_url)
        except ConnectorError as error:
            logger.info("Detalhe Líder indisponível para %s: %s", candidate.external_id, error.code)
            continue
        if detail.external_id != candidate.external_id or detail.evidence.get("sale_unit") != "kg":
            continue
        candidate.name = detail.name[:300]
        candidate.brand = detail.brand[:160]
        candidate.measure = ""
        candidate.external_sku = detail.external_sku[:160]
        candidate.observed_price = detail.observed_price
        candidate.evidence = {**candidate.evidence, **detail.evidence}
        candidate.generated_at = timezone.now()
        candidate.save(
            update_fields=[
                "name",
                "brand",
                "measure",
                "external_sku",
                "observed_price",
                "evidence",
                "generated_at",
            ]
        )
