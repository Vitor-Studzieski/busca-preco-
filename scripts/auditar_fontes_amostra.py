import csv
import os
import random
import sys
from decimal import Decimal
from types import SimpleNamespace

from pricing.auto_mapping import strict_catalog_identity
from pricing.connectors import AccessLimited, ConnectorError, get_connector
from pricing.models import CatalogItem, ListItem, Mapping, MappingCandidate, Retailer
from pricing.normalization import normalize_description

writer = csv.writer(sys.stdout)
writer.writerow(
    [
        "erp",
        "mercado",
        "produto_erp",
        "tipo_registrado",
        "produto_registrado",
        "preco_registrado",
        "preco_fonte",
        "produto_fonte",
        "status",
        "identidade_estrita",
        "url",
    ]
)
ids = set(
    ListItem.objects.filter(product_list_id=1, active=True, product__active=True).values_list(
        "product_id", flat=True
    )
)
randomizer = random.Random(2214)
for market in Retailer.objects.filter(active=True).order_by("id"):
    mappings = list(
        Mapping.objects.filter(retailer=market, product_id__in=ids)
        .select_related("product", "current_price__observation")
        .order_by("id")
    )
    for group in ("exato", "similar"):
        pool = [
            m
            for m in mappings
            if (
                m.evidence.get("correlacao_llama", {}).get("tipo") == "exato"
                if group == "exato"
                else m.evidence.get("correlacao_llama", {}).get("tipo") in ("correlato", "parecido")
            )
            and m.evidence.get("correlacao_llama", {}).get("preco")
        ]
        blocked = False
        selected = (
            pool
            if os.getenv("AUDITAR_TODOS") == "1"
            else randomizer.sample(pool, min(3, len(pool)))
        )
        for mapping in selected:
            suggestion = mapping.evidence["correlacao_llama"]
            external_id = suggestion.get("id_externo", "")
            item = CatalogItem.objects.filter(retailer=market, external_id=external_id).first()
            if item is None:
                item = MappingCandidate.objects.filter(
                    retailer=market, product=mapping.product, external_id=external_id
                ).first()
            base = [
                mapping.product.erp_code,
                market.slug,
                mapping.product.description,
                suggestion.get("tipo", ""),
                suggestion.get("nome", ""),
                suggestion.get("preco", ""),
            ]
            if not market.verified or blocked or not item:
                writer.writerow([*base, "", "", "fonte_bloqueada_ou_item_ausente", "", ""])
                continue
            try:
                key = SimpleNamespace(
                    external_id=item.external_id,
                    external_sku=item.external_sku,
                    external_gtin=item.external_gtin,
                    product_url=item.product_url,
                    catalog_name=item.name,
                    evidence={"candidate_evidence": item.evidence},
                )
                quote = get_connector(market.connector_key).collect_by_key(market, key)
                same = quote.external_id == external_id and normalize_description(
                    quote.name
                ) == normalize_description(suggestion.get("nome", ""))
                writer.writerow(
                    [
                        *base,
                        quote.regular_price,
                        quote.name,
                        "confere"
                        if same and quote.regular_price == Decimal(suggestion["preco"])
                        else "divergencia",
                        strict_catalog_identity(mapping.product.description, quote.name),
                        quote.product_url,
                    ]
                )
            except AccessLimited:
                blocked = True
                writer.writerow([*base, "", "", "acesso_limitado", "", ""])
            except ConnectorError as error:
                writer.writerow([*base, "", "", error.code, "", ""])
            sys.stdout.flush()
