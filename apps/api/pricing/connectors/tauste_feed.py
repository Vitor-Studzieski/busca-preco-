"""Tauste Marília: consume an authorized local snapshot, never a blocked storefront."""

import json
import os
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from rapidfuzz.fuzz import token_sort_ratio

from ..auto_mapping import _name_match_text
from ..normalization import normalize_gtin
from .base import Candidate, ConnectorError, ConnectorUnverified, FormatChanged, PriceQuote


class FeedUnavailable(ConnectorError):
    code = "tauste_feed_missing"


def load_feed():
    path = Path(os.getenv("TAUSTE_FEED", "/feeds/tauste-marilia.json"))
    try:
        with path.open("rb") as f:
            raw = f.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError
        data = json.loads(raw)
        at = datetime.fromisoformat(data["observed_at"])
        if (
            data["store"] != "tauste-marilia"
            or timezone.is_naive(at)
            or not (
                timedelta(0)
                <= timezone.now() - at
                < timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
            )
        ):
            raise ValueError
        rows = {}
        for row in data["products"]:
            pid = row["id"]
            amount = Decimal(str(row["regular_price"]))
            if (
                not isinstance(pid, str)
                or not pid.isdigit()
                or pid in rows
                or not isinstance(row["sku"], str)
                or not row["sku"].strip()
                or not isinstance(row["name"], str)
                or not row["name"].strip()
                or not isinstance(row["available"], bool)
                or row["unit"] not in ("kg", "unidade")
                or not amount.is_finite()
                or amount <= 0
                or amount >= 100000000
                or amount.as_tuple().exponent < -4
            ):
                raise ValueError
            gtin = normalize_gtin(str(row.get("gtin", "")))
            if row.get("gtin") and not gtin:
                raise ValueError
            rows[pid] = PriceQuote(
                pid,
                row["sku"],
                gtin,
                row["name"],
                "",
                "",
                amount,
                None,
                None,
                row["unit"],
                "disponivel" if row["available"] else "indisponivel",
                "",
                evidence={"source": "tauste-marilia-feed", "observed_at": at.isoformat()},
            )
        if not rows:
            raise ValueError
        return rows
    except FileNotFoundError as error:
        raise FeedUnavailable("Tauste Marília aguarda catálogo autorizado.") from error
    except (TypeError, KeyError, ValueError, InvalidOperation, OSError) as error:
        raise FormatChanged("Catálogo Tauste inválido, vencido ou de outra loja.") from error


class TausteFeed:
    key = "tauste"
    allowed_hosts = frozenset({"www.tauste.com.br", "tauste.com.br"})

    def __init__(self):
        self.rows = None

    def search_unit_candidates(self, retailer, term):
        """Return current authorized prices for the independent unit search."""
        from ..unit_search import matching_candidates

        if retailer.slug != "tauste-marilia":
            raise FormatChanged("Unidade não suportada.")
        rows = load_feed()
        candidates = [
            Candidate(
                quote.external_id,
                quote.external_sku,
                quote.external_gtin,
                quote.name,
                "",
                "",
                "",
                quote.regular_price,
                evidence={**quote.evidence, "availability": quote.availability},
            )
            for quote in rows.values()
        ]
        matches = matching_candidates(term, candidates)
        return sorted(matches, key=lambda item: item.evidence["availability"] != "disponivel")[:50]

    def search_candidates(self, retailer, term, limit=20):
        if retailer.slug != "tauste-marilia":
            raise FormatChanged("Unidade não suportada.")
        if self.rows is None:
            self.rows = load_feed()
        query = _name_match_text(term)
        gtin = normalize_gtin(term)
        quotes = sorted(
            self.rows.values(),
            key=lambda q: (
                bool(gtin and q.external_gtin == gtin),
                token_sort_ratio(query, _name_match_text(q.name)),
            ),
            reverse=True,
        )
        return [
            Candidate(
                q.external_id,
                q.external_sku,
                q.external_gtin,
                q.name,
                "",
                "",
                "",
                evidence={**q.evidence, "sale_unit": q.sale_unit},
            )
            for q in quotes
        ][: max(1, min(limit, 50))]

    def collect_by_key(self, retailer, mapping):
        if retailer.slug != "tauste-marilia":
            raise FormatChanged("Unidade não suportada.")
        quote = load_feed().get(mapping.external_id)
        if not quote:
            raise FeedUnavailable("ID ausente no catálogo recebido. Vínculo preservado.")
        return quote

    def candidate_from_url(self, retailer, product_url):
        raise ConnectorUnverified("A identificação do Tauste utiliza o catálogo autorizado.")
