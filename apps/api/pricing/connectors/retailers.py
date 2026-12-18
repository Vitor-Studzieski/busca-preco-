import json
import os
import re
from base64 import b64encode
from dataclasses import replace
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit

from django.utils import timezone
from rapidfuzz.fuzz import token_sort_ratio

from ..normalization import measurement_compatible, normalize_description, normalize_gtin
from .base import (
    Candidate,
    ConnectorUnverified,
    FormatChanged,
    IdentityMismatch,
    NotFound,
    PriceQuote,
)
from .browser import render
from .http import SafeHTTPClient

PRICE_RE = re.compile(r"R\$\s*([0-9.]+,[0-9]{2})", re.I)
LIDER_PRODUCT_PATH = re.compile(r"^/(?P<store>[12])/produto/m/(?P<slug>.+)-(?P<id>[0-9]+)$")
LIDER_SEARCH_PAGE_SIZE = 30
POMPEIA_API = "https://onlinesim.com.br/pompeia/api"
POMPEIA_PRODUCT_PATH = re.compile(r"^/pompeia/details/(?P<barcode>[0-9]+)/?$")


class _VisibleProductText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


def parse_price(value: str) -> Decimal | None:
    match = PRICE_RE.search(value or "")
    if not match:
        return None
    return Decimal(match.group(1).replace(".", "").replace(",", "."))


def rank_search_candidates(candidates, term: str, limit: int):
    query = normalize_description(term)
    return sorted(
        candidates,
        key=lambda candidate: token_sort_ratio(
            query, normalize_description(f"{candidate.brand} {candidate.name}")
        ),
        reverse=True,
    )[: None if limit is None else max(1, min(limit, 50))]


def _unit_of_measurement(value: object, *, default: str = "unidade") -> str:
    if isinstance(value, dict):
        value = next(
            (
                value.get(key)
                for key in ("abbreviation", "abbr", "symbol", "unit", "name")
                if value.get(key)
            ),
            None,
        )
    unit = str(value or default).strip()
    aliases = {
        "g": "g",
        "grama": "g",
        "gramas": "g",
        "kg": "kg",
        "quilo": "kg",
        "quilos": "kg",
        "quilograma": "kg",
        "quilogramas": "kg",
        "l": "l",
        "litro": "l",
        "litros": "l",
        "ml": "ml",
        "mililitro": "ml",
        "mililitros": "ml",
        "un": "unidade",
        "unid": "unidade",
        "unidade": "unidade",
        "unidades": "unidade",
    }
    canonical = aliases.get(unit.casefold())
    if canonical:
        return canonical
    return unit[:24] if len(unit) <= 24 else ""


class LiderResultParser(HTMLParser):
    def __init__(self, expected_store: str, base_url: str, page: int = 1):
        super().__init__(convert_charrefs=True)
        self.expected_store = expected_store
        self.base_url = base_url
        self.page = page
        self.current: dict[str, object] | None = None
        self.candidates: list[Candidate] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a" and self.current is None:
            href = attributes.get("href", "")
            match = LIDER_PRODUCT_PATH.fullmatch(urlsplit(urljoin(self.base_url, href)).path)
            if match and match.group("store") == self.expected_store:
                self.current = {
                    "href": href,
                    "external_id": match.group("id"),
                    "text": [],
                    "name": "",
                    "depth": 1,
                }
        elif self.current is not None:
            if tag == "a":
                self.current["depth"] = int(self.current["depth"]) + 1
            elif tag == "img" and not self.current["name"]:
                self.current["image"] = attributes.get("src", "")
                self.current["name"] = attributes.get("alt", "").strip()

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"].append(data.strip())

    def handle_endtag(self, tag):
        if tag != "a" or self.current is None:
            return
        self.current["depth"] = int(self.current["depth"]) - 1
        if self.current["depth"] > 0:
            return
        text = " ".join(value for value in self.current["text"] if value)
        name = str(self.current["name"] or "").strip()
        price = parse_price(text)
        if name:
            self.candidates.append(
                Candidate(
                    external_id=str(self.current["external_id"]),
                    external_sku="",
                    external_gtin="",
                    name=name,
                    brand="",
                    measure="",
                    product_url=urljoin(self.base_url, str(self.current["href"])),
                    observed_price=price,
                    evidence={
                        "result_page": True,
                        "page": self.page,
                        **image_evidence(self.current),
                        "store_path": f"/{self.expected_store}",
                    },
                )
            )
        self.current = None


class PompeiaConnector:
    key = "pompeia"
    allowed_hosts = frozenset({"onlinesim.com.br"})

    def __init__(self):
        self.http = SafeHTTPClient(self.allowed_hosts)

    def _store_config(self, retailer):
        config = retailer.public_config
        store_id = str(config.get("unit_id", ""))
        if (
            store_id != "897"
            or urlsplit(retailer.base_url).hostname != "onlinesim.com.br"
            or str(config.get("city", "")) != "Pompéia"
            or str(config.get("zip_code", "")) != "17580-000"
        ):
            raise FormatChanged("A unidade da Super Pompéia não corresponde à Loja 02 validada.")
        return config, store_id

    def _headers(self, config, store_id):
        return {
            "store": store_id,
            "isu": str(config.get("isu", "0")),
            "platform": "1",
            "version": str(config.get("app_version", "v2.7.2")),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _verify_store(self, config, store_id, headers):
        body, _, _ = self.http.get(f"{POMPEIA_API}/group/v1.04/init", headers=headers)
        payload = _pompeia_envelope(body)
        if (
            str(payload.get("store_id", "")) != store_id
            or payload.get("city") != config["city"]
            or payload.get("zip_code") != config["zip_code"]
        ):
            raise FormatChanged("A API da Pompéia retornou contexto diferente da Loja 02.")

    def search_candidates(
        self, retailer, term: str, limit: int = 20, *, ranking_term: str = ""
    ) -> list[Candidate]:
        config, store_id = self._store_config(retailer)
        headers = self._headers(config, store_id)
        self._verify_store(config, store_id, headers)
        body, _, _ = self.http.post_json(
            f"{POMPEIA_API}/user/v1.04/findProduct",
            {"name": term},
            headers=headers,
        )
        # The search API sometimes returns a successful empty result as null.
        # Other endpoints still require the full response envelope.
        try:
            envelope = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            envelope = None
        if (
            isinstance(envelope, dict)
            and envelope.get("cod") == 100
            and envelope.get("return") in (None, [])
        ):
            return []
        result = _pompeia_envelope(body)
        return self.parse_candidates(result, ranking_term or term, store_id, limit)

    @staticmethod
    def parse_candidates(
        result: dict[str, object], term: str, store_id: str, limit: int = 20
    ) -> list[Candidate]:
        products = result.get("products")
        offers = result.get("offers_elf") or []
        if not isinstance(products, list) or not isinstance(offers, list):
            raise FormatChanged("A busca da Pompéia alterou o formato da resposta.")
        candidates = []
        seen = set()
        for item in [*products, *offers]:
            if not isinstance(item, dict):
                continue
            sku = str(item.get("sku") or "").strip()
            barcode = str(item.get("barcode") or "").strip()
            gtin14 = normalize_gtin(barcode)
            name = str(item.get("name") or "").strip()
            if not sku or not barcode.isdigit() or not name or sku in seen:
                continue
            seen.add(sku)
            candidates.append(
                Candidate(
                    external_id=sku,
                    external_sku=sku,
                    external_gtin=gtin14,
                    name=name,
                    brand="",
                    measure="",
                    product_url="",
                    observed_price=_decimal(item.get("price")),
                    evidence={
                        "identity_source": "findProduct",
                        "api_version": "v1.04",
                        "store_id": store_id,
                        "barcode": barcode,
                        "offer": item.get("offer"),
                        "sale_unit": "kg" if _is_enabled(item.get("is_kg")) else "",
                    },
                )
            )
        from ..auto_mapping import _name_match_text

        target = _name_match_text(term)
        return sorted(
            candidates,
            key=lambda candidate: (
                token_sort_ratio(target, _name_match_text(candidate.name))
                + (15 if measurement_compatible(term, candidate.name) else 0)
            ),
            reverse=True,
        )[: None if limit is None else max(1, min(limit, 50))]

    def candidate_from_url(self, retailer, product_url: str) -> Candidate:
        config, store_id = self._store_config(retailer)
        match = POMPEIA_PRODUCT_PATH.fullmatch(urlsplit(product_url).path)
        if not match:
            raise FormatChanged("A URL não é uma página de produto da Pompéia.")
        barcode = match.group("barcode")
        headers = self._headers(config, store_id)
        self._verify_store(config, store_id, headers)
        body, _, _ = self.http.get(
            f"{POMPEIA_API}/user/v1.03/productdetails/{barcode}", headers=headers
        )
        try:
            envelope = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            envelope = None
        if (
            isinstance(envelope, dict)
            and envelope.get("cod") == 100
            and envelope.get("return") is None
        ):
            raise NotFound("O produto não foi encontrado na Pompéia.")
        product = _pompeia_envelope(body).get("product")
        if not isinstance(product, dict):
            raise NotFound("O produto não foi encontrado na Pompéia.")

        sku = str(product.get("sku") or "").strip()
        observed_barcode = str(product.get("barcode") or "").strip()
        name = str(product.get("name") or "").strip()
        if not observed_barcode.isdigit() or not sku or not name:
            raise FormatChanged("A resposta da Pompéia não contém a identidade do produto.")
        if observed_barcode != barcode:
            raise IdentityMismatch("A página retornou um produto diferente do informado na URL.")

        return Candidate(
            external_id=sku,
            external_sku=sku,
            external_gtin=normalize_gtin(observed_barcode),
            name=name,
            brand=str(product.get("brand") or "").strip(),
            measure="kg" if _is_enabled(product.get("is_kg")) else "",
            product_url=urljoin(retailer.base_url, f"details/{barcode}"),
            observed_price=_decimal(product.get("price")),
            evidence={
                "identity_source": "manual_product_url",
                "api_version": "v1.03",
                "store_id": store_id,
                "barcode": observed_barcode,
            },
        )

    def collect_by_key(self, retailer, mapping):
        config, store_id = self._store_config(retailer)
        headers = self._headers(config, store_id)
        self._verify_store(config, store_id, headers)
        candidate_evidence = mapping.evidence.get("candidate_evidence", {})
        if not isinstance(candidate_evidence, dict):
            candidate_evidence = {}
        barcode = str(candidate_evidence.get("barcode") or mapping.external_gtin or "")
        sku = str(mapping.external_sku or mapping.external_id or "")
        if not barcode and sku:
            # Legacy CSVs only carry the SKU. Resolve a unique store barcode
            # before requesting details. Never copy a search result price.
            for term in dict.fromkeys([mapping.catalog_name, sku]):
                if not term:
                    continue
                body, _, _ = self.http.post_json(
                    f"{POMPEIA_API}/user/v1.04/findProduct", {"name": term}, headers=headers
                )
                items = _pompeia_envelope(body)
                codes = {
                    str(row.get("barcode"))
                    for row in [*(items.get("products") or []), *(items.get("offers_elf") or [])]
                    if isinstance(row, dict)
                    and str(row.get("sku")) == sku
                    and str(row.get("barcode")).isdigit()
                }
                if len(codes) == 1:
                    barcode = codes.pop()
                    break
            if not barcode:
                raise NotFound("SKU sem código de barras único na Loja 02.")
        barcode_gtin = normalize_gtin(barcode)
        if (
            not barcode.isdigit()
            or not sku
            or (mapping.external_id and mapping.external_id != sku)
            or (mapping.external_sku and mapping.external_sku != sku)
            or (mapping.external_gtin and barcode_gtin != mapping.external_gtin)
        ):
            raise FormatChanged("O vínculo da Pompéia não guarda a chave de produto validada.")
        body, _, _ = self.http.get(
            f"{POMPEIA_API}/user/v1.03/productdetails/{barcode}", headers=headers
        )
        try:
            envelope = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            envelope = None
        if (
            isinstance(envelope, dict)
            and envelope.get("cod") == 100
            and envelope.get("return") is None
        ):
            raise NotFound("O produto não foi encontrado na Pompéia.")
        product = _pompeia_envelope(body).get("product")
        if not isinstance(product, dict):
            raise FormatChanged("A página de detalhes da Pompéia não retornou o produto.")
        return self.parse_quote(product, mapping, barcode, store_id)

    @staticmethod
    def parse_quote(product: dict[str, object], mapping, barcode: str, store_id: str) -> PriceQuote:
        sku = str(product.get("sku") or "").strip()
        observed_barcode = str(product.get("barcode") or "").strip()
        name = str(product.get("name") or "").strip()
        observed_gtin = normalize_gtin(observed_barcode)
        if not observed_barcode.isdigit() or not sku or not name:
            raise FormatChanged(
                "A resposta da Pompéia não contém a identidade completa do produto."
            )
        if (
            observed_barcode != barcode
            or (mapping.external_sku and sku != mapping.external_sku)
            or (mapping.external_id and sku != mapping.external_id)
            or (mapping.external_gtin and observed_gtin != mapping.external_gtin)
        ):
            raise IdentityMismatch(
                "A identidade do produto da Pompéia divergiu do vínculo confirmado."
            )
        price = _decimal(product.get("price"))
        if price is None or price <= 0:
            raise FormatChanged("A resposta de detalhes da Pompéia não contém preço positivo.")
        offer = product.get("offer")
        offer = offer if isinstance(offer, dict) else {}
        offer_price = _decimal(offer.get("offer_price"))
        try:
            offer_finish_date = date.fromisoformat(str(offer.get("offer_finish_date") or ""))
        except ValueError:
            offer_finish_date = None
        offer_is_active = (
            _is_enabled(product.get("is_sale"))
            and offer_finish_date is not None
            and offer_finish_date >= timezone.localdate()
            and offer_price is not None
            and Decimal("0") < offer_price < price
        )
        promotional = None
        club_price = None
        quantity_offer = ()
        if offer_is_active:
            offer_is_club = _is_enabled(offer.get("is_offer_club"))
            amount_connect = _decimal(offer.get("amount_connect")) or Decimal("0")
            offer_connect = _decimal(offer.get("offer_connect")) or Decimal("0")
            if amount_connect > 0 or offer_connect > 0:
                quantity_offer = (
                    {
                        "minimum_quantity": str(amount_connect) if amount_connect > 0 else "",
                        "price": str(offer_price),
                        "offer_connect": str(offer_connect),
                        "campaign_id": str(offer.get("campaign_id") or ""),
                    },
                )
            elif offer_is_club:
                club_price = offer_price
            else:
                promotional = offer_price
        return PriceQuote(
            external_id=sku,
            external_sku=sku,
            external_gtin=observed_gtin,
            name=name,
            brand="",
            measure="",
            regular_price=price,
            promotional_price=promotional,
            club_price=club_price,
            sale_unit="kg" if product.get("is_kg") == 1 else "unidade",
            availability="",
            product_url="",
            quantity_offer=quantity_offer,
            evidence={
                "identity_source": "productdetails",
                "price_source": "productdetails.price",
                "store_id": store_id,
                "barcode": observed_barcode,
                "api_version": "v1.03",
                "offer": offer or None,
                "offer_active": offer_is_active,
                "offer_finish_date": offer_finish_date.isoformat() if offer_finish_date else "",
            },
        )


class JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._active = False
        self._parts: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type", "").lower() == "application/ld+json":
            self._active = True
            self._parts = []

    def handle_data(self, data):
        if self._active:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._active:
            self.blocks.append("".join(self._parts))
            self._active = False


def image_evidence(product: dict) -> dict[str, str]:
    image = product.get("image")
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url")
    return {"image_url": image} if isinstance(image, str) and image.startswith("https://") else {}


class ConfiancaConnector:
    key = "confianca"
    allowed_hosts = frozenset({"www.confianca.com.br"})
    product_path = re.compile(r"^/marilia/p/[^/]+/(?P<id>[0-9]+)$")

    def __init__(self):
        self.http = SafeHTTPClient(self.allowed_hosts)

    def _validate_store(self, retailer):
        config = retailer.public_config
        if (
            urlsplit(retailer.base_url).hostname != "www.confianca.com.br"
            or urlsplit(retailer.base_url).path.rstrip("/") != "/marilia"
            or config.get("price_list") != "DefaultPriceListEsmeralda"
        ):
            raise FormatChanged("A configuração não corresponde à loja Confiança Marília validada.")

    @staticmethod
    def _verify_store_context(body: bytes):
        html = body.decode("utf-8", "replace")
        if "DefaultPriceListEsmeralda" not in html or "ConfiancaEsmeralda" not in html:
            raise FormatChanged("A página do Confiança não confirmou a lista da unidade Marília.")
        return _jsonld_products(body)

    @staticmethod
    def _product_identity(product: dict[str, object], base_url: str):
        offer = product.get("offers")
        if isinstance(offer, list):
            offer = offer[0] if offer else {}
        offer = offer if isinstance(offer, dict) else {}
        product_id = str(product.get("productId") or product.get("sku") or "").strip()
        sku = str(product.get("sku") or product_id).strip()
        name = str(product.get("name") or "").strip()
        brand = product.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name", "")
        product_url = str(offer.get("url") or product.get("url") or product.get("@id") or "")
        if product_url.startswith("http://www.confianca.com.br/"):
            product_url = "https://" + product_url.removeprefix("http://")
        product_url = urljoin(base_url, product_url)
        match = ConfiancaConnector.product_path.fullmatch(urlsplit(product_url).path)
        if (
            not product_id
            or not sku
            or not name
            or urlsplit(product_url).hostname != "www.confianca.com.br"
            or not match
            or match.group("id") != product_id
        ):
            return None
        return product_id, sku, name, offer, product_url, product

    def candidate_from_url(self, retailer, product_url: str) -> Candidate:
        self._validate_store(retailer)
        parts = urlsplit(product_url)
        match = self.product_path.fullmatch(parts.path)
        if not match or parts.hostname not in self.allowed_hosts:
            raise FormatChanged("Informe um produto do Confiança Marília.")
        body, final, _ = self.http.get(product_url)
        if urlsplit(final).path != parts.path:
            raise IdentityMismatch("O endereço final do Confiança divergiu do solicitado.")
        products = self._verify_store_context(body)
        for row in self.parse_candidates(products, retailer.base_url, 50):
            if row.external_id == match["id"] and urlsplit(row.product_url).path == parts.path:
                return row
        raise IdentityMismatch("O Confiança não confirmou a identidade do produto.")

    def search_candidates(
        self, retailer, term: str, limit: int = 20, *, ranking_term: str = ""
    ) -> list[Candidate]:
        self._validate_store(retailer)
        candidates = {}
        for page in range(1, 11 if limit > 16 else 2):
            query = urlencode({"Ntt": term, "Nrpp": 16, "page": page})
            url = f"{retailer.base_url.rstrip('/')}/search?{query}"
            body, final_url, _ = self.http.get(url)
            if urlsplit(final_url).path.rstrip("/") != "/marilia/search":
                raise FormatChanged("A busca do Confiança saiu da unidade Marília.")
            products = self._verify_store_context(body)
            rows = self.parse_candidates(products, retailer.base_url, 50)
            previous_count = len(candidates)
            for candidate in rows:
                candidates.setdefault(candidate.external_id, candidate)
            if len(candidates) == previous_count or len(products) < 16:
                break
        if ranking_term:
            from ..auto_mapping import _name_match_text

            target = _name_match_text(ranking_term)
            return sorted(
                candidates.values(),
                key=lambda candidate: (
                    token_sort_ratio(
                        target, _name_match_text(f"{candidate.brand} {candidate.name}")
                    ),
                    measurement_compatible(ranking_term, candidate.name, candidate.measure),
                ),
                reverse=True,
            )[: max(1, min(limit, 50))]
        return rank_search_candidates(candidates.values(), term, limit)

    @classmethod
    def parse_candidates(
        cls, products: list[dict[str, object]], base_url: str, limit: int = 20
    ) -> list[Candidate]:
        candidates = []
        seen = set()
        for product in products:
            identity = cls._product_identity(product, base_url)
            if not identity:
                continue
            product_id, sku, name, offer, product_url, source = identity
            if product_id in seen:
                continue
            seen.add(product_id)
            gtin = ""
            for key in ("gtin14", "gtin13", "gtin12", "gtin8"):
                gtin = normalize_gtin(str(product.get(key) or ""))
                if gtin:
                    break
            candidates.append(
                Candidate(
                    external_id=product_id,
                    external_sku=sku,
                    external_gtin=gtin,
                    name=name,
                    brand=str(source.get("brand", "") or "").strip()
                    if not isinstance(source.get("brand"), dict)
                    else str(source["brand"].get("name", "")).strip(),
                    measure="",
                    product_url=product_url,
                    observed_price=_decimal(offer.get("price")),
                    evidence={
                        **image_evidence(product),
                        "identity_source": "jsonld_itemlist",
                        "site": "ConfiancaEsmeralda",
                        "price_list": "DefaultPriceListEsmeralda",
                        "availability": str(offer.get("availability") or ""),
                    },
                )
            )
        return candidates[: max(1, min(limit, 50))]

    @staticmethod
    def _visible_kg_price(body: bytes, name: str, package_price: Decimal) -> Decimal | None:
        parser = _VisibleProductText()
        parser.feed(body.decode("utf-8", "replace"))
        visible = " ".join(parser.parts)
        price_pattern = r"R\$\s*[0-9.]+,[0-9]{2}"
        name_pattern = re.escape(" ".join(name.split()))
        pattern = (
            rf"{name_pattern}(?:\s+{name_pattern})?\s+"
            rf"({price_pattern})\s+({price_pattern})\s*/\s*KG\b"
        )
        for match in re.finditer(pattern, visible, re.I):
            if parse_price(match.group(1)) == package_price:
                price = parse_price(match.group(2))
                if price and price > 0:
                    return price
        return None

    def with_kg_price(self, retailer, candidate: Candidate) -> Candidate:
        self._validate_store(retailer)
        body, final_url, _ = self.http.get(candidate.product_url)
        if urlsplit(final_url).path != urlsplit(candidate.product_url).path:
            return candidate
        products = self._verify_store_context(body)
        product = next(
            (
                p
                for p in products
                if str(p.get("productId") or p.get("sku")) == candidate.external_id
            ),
            None,
        )
        if not product:
            return candidate
        identity = self._product_identity(product, retailer.base_url)
        if not identity or identity[2] != candidate.name:
            return candidate
        price = _decimal(identity[3].get("price"))
        if price is None or price != candidate.observed_price:
            return candidate
        unit_price = self._visible_kg_price(body, candidate.name, price)
        if not unit_price:
            return candidate
        return replace(
            candidate,
            observed_price=unit_price,
            evidence={
                **candidate.evidence,
                "sale_unit": "kg",
                "unit_price_source": "visible_price_kg",
                "package_price": str(price),
            },
        )

    def collect_by_key(self, retailer, mapping):
        self._validate_store(retailer)
        product_url = str(mapping.product_url or "")
        match = self.product_path.fullmatch(urlsplit(product_url).path)
        if urlsplit(product_url).hostname != "www.confianca.com.br" or not match:
            raise FormatChanged("O vínculo não contém uma URL de produto do Confiança Marília.")
        if match.group("id") != mapping.external_id:
            raise IdentityMismatch("A URL do Confiança divergiu do ID confirmado.")
        body, final_url, _ = self.http.get(product_url)
        if urlsplit(final_url).path != urlsplit(product_url).path:
            raise FormatChanged("A página de produto do Confiança mudou de endereço.")
        products = self._verify_store_context(body)
        product = next(
            (
                item
                for item in products
                if str(item.get("productId") or item.get("sku")) == mapping.external_id
            ),
            None,
        )
        if not product:
            raise IdentityMismatch("A página do Confiança não confirmou o ID do produto.")
        quote = self.parse_quote(product, mapping)
        if (
            mapping.evidence.get("candidate_evidence", {}).get("unit_price_source")
            == "visible_price_kg"
        ):
            unit_price = self._visible_kg_price(body, quote.name, quote.regular_price)
            if not unit_price:
                raise FormatChanged("O preço por kg do Confiança não foi confirmado na página.")
            quote = replace(
                quote,
                regular_price=unit_price,
                sale_unit="kg",
                evidence={
                    **quote.evidence,
                    "unit_price_source": "visible_price_kg",
                    "package_price": str(quote.regular_price),
                },
            )
        return quote

    @staticmethod
    def parse_quote(product: dict[str, object], mapping) -> PriceQuote:
        identity = ConfiancaConnector._product_identity(
            product, "https://www.confianca.com.br/marilia/"
        )
        if not identity:
            raise FormatChanged("Os dados do produto do Confiança mudaram de formato.")
        product_id, sku, name, offer, product_url, source = identity
        observed_gtin = ""
        for key in ("gtin14", "gtin13", "gtin12", "gtin8"):
            observed_gtin = normalize_gtin(str(source.get(key) or ""))
            if observed_gtin:
                break
        if mapping.external_sku and sku and sku != mapping.external_sku:
            raise IdentityMismatch("O SKU atual do Confiança divergiu do vínculo confirmado.")
        if mapping.external_gtin and observed_gtin and observed_gtin != mapping.external_gtin:
            raise IdentityMismatch("O GTIN atual do Confiança divergiu do vínculo confirmado.")
        price = _decimal(offer.get("price"))
        if price is None or price <= 0:
            raise FormatChanged("A página do Confiança não contém preço positivo.")
        availability = str(offer.get("availability") or "")
        if availability.endswith("InStock"):
            availability = "disponivel"
        elif availability.endswith(("OutOfStock", "SoldOut")):
            availability = "indisponivel"
        else:
            availability = ""
        brand = source.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name", "")
        return PriceQuote(
            external_id=product_id,
            external_sku=sku,
            external_gtin=observed_gtin,
            name=name,
            brand=str(brand or ""),
            measure="",
            regular_price=price,
            promotional_price=None,
            club_price=None,
            sale_unit="",
            availability=availability,
            product_url=product_url,
            evidence={
                **image_evidence(product),
                "identity_source": "jsonld_product",
                "price_source": "offers.price",
                "site": "ConfiancaEsmeralda",
                "price_list": "DefaultPriceListEsmeralda",
                "availability": str(offer.get("availability") or ""),
            },
        )


class LiderConnector:
    rendered_search = False
    key = "lider"
    allowed_hosts = frozenset({"www.smlider.com.br"})

    def __init__(self):
        self.http = SafeHTTPClient(self.allowed_hosts)

    def catalog_search_page(self, retailer, term: str, page: int) -> list[Candidate]:
        store_id = str(retailer.public_config.get("store_path", "")).strip("/")
        if store_id not in {"1", "2"}:
            raise FormatChanged("A unidade do Super Líder não foi confirmada.")
        path = f"/{store_id}/busca"
        url = f"https://www.smlider.com.br{path}?{urlencode({'q': term, 'page': page})}"
        body, final_url, _ = self.http.get(url)
        if urlsplit(final_url).path.rstrip("/") != path:
            raise FormatChanged("A resposta do Super Líder saiu da unidade solicitada.")
        parser = LiderResultParser(store_id, final_url, page=page)
        parser.feed(body.decode("utf-8", "replace"))
        return parser.candidates

    def search_candidates(self, retailer, term: str, limit: int = 20) -> list[Candidate]:
        store_path = str(retailer.public_config.get("store_path", ""))
        store_id = store_path.strip("/")
        if store_id not in {"1", "2"}:
            raise FormatChanged("A unidade do Super Líder não foi confirmada.")
        path = f"{store_path.rstrip('/')}/busca"
        base_url = f"https://www.smlider.com.br{path}"

        def parse_page(page: int):
            url = f"{base_url}?{urlencode({'q': term, 'page': page})}"
            body, final_url, _ = self.http.get(url)
            if urlsplit(final_url).path.rstrip("/") != path.rstrip("/"):
                raise FormatChanged("A resposta do Super Líder saiu da unidade solicitada.")
            parser = LiderResultParser(store_id, final_url, page=page)
            parser.feed(body.decode("utf-8", "replace"))
            if (
                not self.rendered_search
                and not parser.candidates
                and b"<script" in body
                and b"__next" in body
            ):
                self.rendered_search = True
                rendered = render(
                    self.http, final_url, body, f'a[href*="/{store_id}/produto/m/"] img[alt]'
                )
                if rendered != body:
                    parser = LiderResultParser(store_id, final_url, page=page)
                    parser.feed(rendered.decode("utf-8", "replace"))
                    parser.candidates = [
                        c
                        for c in parser.candidates
                        if urlsplit(c.product_url).hostname in self.allowed_hosts
                    ]
            return parser.candidates

        candidates = []
        max_pages = 1 if limit <= 15 else (10 if limit > LIDER_SEARCH_PAGE_SIZE else 2)
        for page in range(1, max_pages + 1):
            page_candidates = parse_page(page)
            candidates.extend(page_candidates)
            if len(page_candidates) < LIDER_SEARCH_PAGE_SIZE:
                break
        unique = {}
        for candidate in candidates:
            unique.setdefault((candidate.external_id, candidate.product_url), candidate)
        query_text = normalize_description(term)
        ranked = sorted(
            unique.values(),
            key=lambda candidate: (
                -token_sort_ratio(query_text, normalize_description(candidate.name)),
                int(candidate.evidence.get("page", 1)),
            ),
        )
        return ranked[: max(1, min(limit, 50))]

    def candidate_from_url(self, retailer, product_url: str) -> Candidate:
        store_id = str(retailer.public_config.get("store_path", "")).strip("/")
        match = LIDER_PRODUCT_PATH.fullmatch(urlsplit(product_url).path)
        if store_id not in {"1", "2"} or not match or match.group("store") != store_id:
            raise FormatChanged("A URL não pertence à unidade selecionada do Super Líder.")
        body, final_url, _ = self.http.get(product_url)
        if urlsplit(final_url).path != urlsplit(product_url).path:
            raise IdentityMismatch("O endereço final do Líder divergiu do solicitado.")
        product = _lider_product_state(body.decode("utf-8", "replace"), match.group("id"))
        if not product or str(product.get("modelId")) != match.group("id"):
            raise FormatChanged("A página não retornou a identidade do produto esperado.")
        sale_unit = _unit_of_measurement(product.get("unitOfMeasurement"), default="")
        return Candidate(
            external_id=match.group("id"),
            external_sku=str(product.get("code") or ""),
            external_gtin="",
            name=str(product.get("name") or "").strip(),
            brand=str(product.get("brand") or "").strip() if product.get("brand") else "",
            # quantityDescription is an order increment and can be rounded.
            measure="",
            product_url=final_url,
            observed_price=_decimal(product.get("price")),
            evidence={
                "identity_source": "server_rendered_product_state",
                "unit": store_id,
                "sale_unit": sale_unit,
            },
        )

    def collect_by_key(self, retailer, mapping):
        store_path = str(retailer.public_config.get("store_path", "")).rstrip("/")
        store_id = store_path.strip("/")
        if store_id not in {"1", "2"} or not mapping.product_url:
            raise FormatChanged("O mapeamento não tem a URL validada da unidade do Super Líder.")
        parts = urlsplit(mapping.product_url)
        expected_prefix = f"{store_path}/produto/m/"
        match = LIDER_PRODUCT_PATH.fullmatch(parts.path)
        if parts.hostname != "www.smlider.com.br" or not match or match.group("store") != store_id:
            raise FormatChanged("A URL do produto não pertence à unidade confirmada.")
        if mapping.external_id and mapping.external_id != match.group("id"):
            raise IdentityMismatch("O ID da URL mudou em relação ao mapeamento.")
        body, final_url, _ = self.http.get(mapping.product_url)
        if urlsplit(final_url).path != parts.path or not urlsplit(final_url).path.startswith(
            expected_prefix
        ):
            raise FormatChanged("A página do Super Líder saiu da unidade mapeada.")
        product = _lider_product_state(body.decode("utf-8", "replace"), match.group("id"))
        if product is None:
            rendered = render(self.http, final_url, body, "script:has-text('EcommerceProduct')")
            product = _lider_product_state(rendered.decode("utf-8", "replace"), match.group("id"))
        if product is None:
            raise FormatChanged("A página do Super Líder não retornou os dados do produto.")
        if str(product.get("modelId")) != match.group("id"):
            raise IdentityMismatch("A página não contém a identidade esperada do produto.")
        name = str(product.get("name") or "").strip()
        price = _decimal(product.get("price"))
        if not name or price is None or price <= 0:
            raise FormatChanged("A página não contém nome e preço válidos do produto.")
        discount_price = _decimal(product.get("priceWithDiscount"))
        promotional = discount_price if discount_price and 0 < discount_price < price else None
        brand = str(product.get("brand") or "").strip() if product.get("brand") else ""
        stock = product.get("stock")
        availability = (
            "disponivel"
            if isinstance(stock, (int, float)) and stock > 0
            else ("indisponivel" if stock == 0 else "")
        )
        from .base import PriceQuote

        return PriceQuote(
            external_id=match.group("id"),
            external_sku=str(product.get("code") or ""),
            external_gtin="",
            name=name,
            brand=brand,
            measure="",
            regular_price=price,
            promotional_price=promotional,
            club_price=None,
            sale_unit=_unit_of_measurement(product.get("unitOfMeasurement")),
            availability=availability,
            product_url=final_url,
            quantity_offer=tuple(product.get("wholesale") or ()),
            evidence={
                "identity_source": "server_rendered_product_state",
                "store_path": store_path,
                "product_model_id": match.group("id"),
                "commerce_id": str(product.get("id") or ""),
                "price_fields": {
                    "price": product.get("price"),
                    "priceWithDiscount": product.get("priceWithDiscount"),
                },
            },
        )


class TausteSearchParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.current: dict[str, object] | None = None
        self.active_text = ""
        self.name_depth = 0
        self.brand_depth = 0
        self.candidates: list[Candidate] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "li" and "product-item" in classes:
            self.current = {"id": "", "url": "", "name": [], "price": None, "brand": ""}
        elif self.current is not None:
            if tag == "div" and "price-box" in classes:
                self.current["id"] = attributes.get("data-product-id", "")
            elif tag == "span" and "price-wrapper" in classes:
                self.current["price"] = _decimal(attributes.get("data-price-amount"))
            elif tag == "a" and "product-item-photo" in classes:
                self.current["url"] = urljoin(self.base_url, attributes.get("href", ""))
            elif tag == "strong" and "product-item-name" in classes:
                self.name_depth += 1
            elif tag == "strong" and "product-item-brand" in classes:
                self.brand_depth += 1
            elif tag == "a" and self.name_depth:
                self.active_text = "name"
            elif tag == "a" and self.brand_depth:
                self.active_text = "brand"

    def handle_data(self, data):
        if self.current is None or not self.active_text:
            return
        if self.active_text == "name":
            self.current["name"].append(data.strip())
        else:
            self.current["brand"] += data.strip()

    def handle_endtag(self, tag):
        if tag == "a":
            self.active_text = ""
        if tag == "strong":
            self.name_depth = max(0, self.name_depth - 1)
            self.brand_depth = max(0, self.brand_depth - 1)
        if tag != "li" or self.current is None:
            return
        name = " ".join(self.current["name"]).strip()
        product_url = str(self.current["url"])
        product_id = str(self.current["id"])
        if (
            name
            and product_id.isdigit()
            and urlsplit(product_url).hostname == urlsplit(self.base_url).hostname
            and "/marilia/" in urlsplit(product_url).path
        ):
            self.candidates.append(
                Candidate(
                    external_id=product_id,
                    external_sku="",
                    external_gtin="",
                    name=name,
                    brand=str(self.current["brand"]).strip(),
                    measure="",
                    product_url=product_url,
                    observed_price=self.current["price"],
                    evidence={"result_page": True, "market_path": "/marilia/"},
                )
            )
        self.current = None


class TausteDetailParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.title_depth = 0
        self.sku_parts: list[str] = []
        self.sku_depth = 0
        self.in_available_stock = False
        self.has_stock = False
        self.set_product_script = False
        self.script_depth = 0
        self.script_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "title":
            self.title_depth += 1
        if attributes.get("itemprop") == "sku":
            self.sku_depth += 1
        classes = set((attributes.get("class") or "").split())
        if "stock" in classes:
            self.in_available_stock = "available" in classes
        if tag == "script":
            self.script_depth += 1
            self.set_product_script = "magentoStorefrontEvents.context.setProduct(" in (
                attributes.get("data-role") or ""
            )

    def handle_data(self, data):
        if self.title_depth:
            self.title_parts.append(data)
        if self.sku_depth:
            self.sku_parts.append(data)
        if self.in_available_stock and "estoque" in data.casefold():
            self.has_stock = True
        if self.script_depth:
            self.script_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "title" and self.title_depth:
            self.title_depth -= 1
        if tag == "div" and self.sku_depth:
            self.sku_depth -= 1
        if tag == "script" and self.script_depth:
            self.script_depth -= 1


class TausteConnector:
    key = "tauste"
    allowed_hosts = frozenset({"tauste.com.br", "www.tauste.com.br"})

    def __init__(self):
        self.http = SafeHTTPClient(self.allowed_hosts)

    def search_home_candidates(self, retailer, term):
        from ..unit_search import matching_candidates

        if retailer.slug != "tauste-marilia":
            raise FormatChanged("Unidade não suportada.")
        body, final_url, _ = self._page("https://www.tauste.com.br/marilia")
        if urlsplit(final_url).path.rstrip("/") != "/marilia":
            raise FormatChanged("A página inicial saiu da unidade Marília.")
        parser = TausteSearchParser(final_url)
        parser.feed(body.decode("utf-8", "replace"))
        return [
            replace(
                candidate,
                evidence={
                    **candidate.evidence,
                    "source": "tauste-marilia-home",
                    "observed_at": timezone.now().isoformat(),
                },
            )
            for candidate in matching_candidates(term, parser.candidates)
        ]

    def _page(self, url: str) -> tuple[bytes, str, int]:
        body, final_url, status = self.http.get(url)
        if status == 200 and "/catalogsearch/" in urlsplit(final_url).path:
            body = render(self.http, final_url, body, ".product-item")
        return body, final_url, status

    def search_candidates(
        self, retailer, term: str, limit: int = 20, *, include_search_price: bool = False
    ) -> list[Candidate]:
        store_path = str(retailer.public_config.get("store_path", "/marilia")).rstrip("/")
        if store_path != "/marilia":
            raise FormatChanged("A praça do Tauste não está confirmada como Marília.")
        candidates = {}
        for page in range(1, 4 if limit > 20 else 2):
            query = urlencode({"q": term, "p": page})
            url = f"https://tauste.com.br{store_path}/catalogsearch/result/?{query}"
            body, final_url, status = self._page(url)
            path = urlsplit(final_url).path
            if (
                status != 200
                or not path.startswith(f"{store_path}/")
                or path.endswith(".html")
                and path.count("/") > 2
            ):
                break
            parser = TausteSearchParser(final_url)
            parser.feed(body.decode("utf-8", "replace"))
            previous_count = len(candidates)
            for candidate in parser.candidates:
                # Search prices can include discounts. Read the product page for
                # the regular and promotional prices before recording them.
                candidates.setdefault(
                    candidate.external_id,
                    candidate if include_search_price else replace(candidate, observed_price=None),
                )
            if len(candidates) == previous_count or len(parser.candidates) < 50:
                break
        return rank_search_candidates(candidates.values(), term, limit)

    def collect_by_key(self, retailer, mapping):
        if not mapping.product_url:
            raise FormatChanged("O mapeamento do Tauste precisa conter a URL pública do produto.")
        parts = urlsplit(mapping.product_url)
        if (
            parts.hostname not in self.allowed_hosts
            or not parts.path.startswith("/marilia/")
            or not parts.path.endswith(".html")
        ):
            raise FormatChanged("A URL do produto não pertence ao Tauste Marília.")
        body, final_url, _ = self._page(mapping.product_url)
        if urlsplit(final_url).path != parts.path:
            raise FormatChanged("A página do produto redirecionou para outro endereço.")
        source = body.decode("utf-8", "replace")
        parser = TausteDetailParser()
        parser.feed(source)
        state = _tauste_product_state(source)
        if not state:
            raise FormatChanged("A página do Tauste não contém os dados estruturados do produto.")
        name = str(state.get("name") or "").strip()
        product_id = str(state.get("productId") or "")
        sku = str(state.get("sku") or "").strip()
        pricing = state.get("pricing") if isinstance(state.get("pricing"), dict) else {}
        regular = _decimal(pricing.get("regularPrice"))
        special = _decimal(pricing.get("specialPrice"))
        if mapping.external_id and product_id and mapping.external_id != product_id:
            raise IdentityMismatch("O ID atual do Tauste divergiu do mapeamento confirmado.")
        if not product_id.isdigit() or not name or regular is None or regular <= 0:
            raise FormatChanged("A página do Tauste não contém nome e preço válidos do produto.")
        promotional = special if special and 0 < special < regular else None
        from .base import PriceQuote

        return PriceQuote(
            external_id=product_id,
            external_sku=sku,
            external_gtin="",
            name=name,
            brand="",
            measure="",
            regular_price=regular,
            promotional_price=promotional,
            club_price=None,
            sale_unit="unidade",
            availability="disponivel" if parser.has_stock else "",
            product_url=final_url,
            evidence={
                "identity_source": "magento_storefront_context",
                "price_source": "magento_storefront_context.pricing.regularPrice",
                "product_id": product_id,
                "sku": sku,
                "special_from_date": state.get("specialFromDate"),
                "special_to_date": state.get("specialToDate"),
            },
        )

    def candidate_from_url(self, retailer, product_url: str) -> Candidate:
        parts = urlsplit(product_url)
        if (
            parts.hostname not in self.allowed_hosts
            or not parts.path.startswith("/marilia/")
            or not parts.path.endswith(".html")
        ):
            raise FormatChanged("A URL não pertence a um produto público do Tauste Marília.")
        body, final_url, _ = self._page(product_url)
        state = _tauste_product_state(body.decode("utf-8", "replace"))
        if not state or not str(state.get("productId", "")).isdigit():
            raise FormatChanged("A página do Tauste não retornou a identidade do produto.")
        pricing = state.get("pricing") if isinstance(state.get("pricing"), dict) else {}
        return Candidate(
            external_id=str(state["productId"]),
            external_sku=str(state.get("sku") or ""),
            external_gtin="",
            name=str(state.get("name") or "").strip(),
            brand="",
            measure="",
            product_url=final_url,
            observed_price=_decimal(pricing.get("regularPrice")),
            evidence={
                "identity_source": "magento_storefront_context",
                "sku": str(state.get("sku") or ""),
            },
        )


class AtacadaoConnector:
    key = "atacadao"
    allowed_hosts = frozenset({"www.atacadao.com.br", "new.atacadao.com.br"})
    product_path = re.compile(r"^/[^/]+/p$")

    def __init__(self):
        self.http = SafeHTTPClient(self.allowed_hosts)

    def _validate_store(self, retailer):
        config = retailer.public_config
        if (
            urlsplit(retailer.base_url).hostname != "www.atacadao.com.br"
            or urlsplit(retailer.base_url).path.rstrip("/") != "/loja/marilia"
            or config.get("seller") != "atacadaobr630"
            or config.get("sales_channel") != "1"
            or config.get("postal_code") != "17507-650"
            or not config.get("region_id")
        ):
            raise FormatChanged("A configuração não corresponde à unidade do Atacadão Marília.")
        return config

    @staticmethod
    def _offer_for_store(product: dict[str, object], seller: str):
        offers = product.get("offers")
        records = offers.get("offers") if isinstance(offers, dict) else None
        if not isinstance(records, list):
            return [], None
        matches = [
            item
            for item in records
            if isinstance(item, dict)
            and isinstance(item.get("seller"), dict)
            and str(item["seller"].get("identifier") or "") == seller
        ]
        one_unit = [
            item
            for item in matches
            if _decimal(item.get("price")) is not None
            and _decimal(item.get("price")) > 0
            and int(item.get("minQuantity") or 1) <= 1
        ]
        selected = (
            min(one_unit, key=lambda item: int(item.get("minQuantity") or 1)) if one_unit else None
        )
        return matches, selected

    @staticmethod
    def _product_url(product: dict[str, object]) -> str:
        breadcrumb = product.get("breadcrumbList")
        elements = breadcrumb.get("itemListElement") if isinstance(breadcrumb, dict) else None
        item = elements[-1].get("item") if isinstance(elements, list) and elements else ""
        if isinstance(item, str) and item:
            product_url = urljoin("https://www.atacadao.com.br", item)
            parts = urlsplit(product_url)
            return (
                product_url
                if parts.hostname == "www.atacadao.com.br"
                and AtacadaoConnector.product_path.fullmatch(parts.path)
                else ""
            )
        slug = str(product.get("slug") or "").strip("/")
        return f"https://www.atacadao.com.br/{slug}/p" if slug else ""

    def _search(self, retailer, term: str, limit: int, *, after: int = 0):
        config = self._validate_store(retailer)
        seller = str(config["seller"])
        channel = json.dumps(
            {
                "salesChannel": str(config["sales_channel"]),
                "seller": seller,
                "regionId": str(config["region_id"]),
            },
            separators=(",", ":"),
        )
        regional_seller = b64encode(f"SW#{seller}".encode()).decode()
        variables = {
            "first": max(1, min(limit, 50)),
            "after": str(after),
            "sort": "score_desc",
            "term": term,
            "selectedFacets": [
                {"key": "region-id", "value": regional_seller},
                {"key": "channel", "value": channel},
                {"key": "locale", "value": "pt-BR"},
            ],
        }
        query = urlencode(
            {
                "operationName": "ProductsQuery",
                "variables": json.dumps(variables, ensure_ascii=False, separators=(",", ":")),
            }
        )
        url = f"https://www.atacadao.com.br/api/graphql?{query}"
        body, final_url, _ = self.http.get(url)
        if urlsplit(final_url).hostname != "www.atacadao.com.br":
            raise FormatChanged("A busca do Atacadão saiu do domínio oficial.")
        try:
            payload = json.loads(body)
            search = payload["data"]["search"]
            edges = search["products"]["edges"]
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise FormatChanged("A busca do Atacadão alterou o formato da resposta.") from error
        return config, search, edges

    def search_candidates(self, retailer, term: str, limit: int = 20) -> list[Candidate]:
        edges = []
        page_size = max(1, min(limit, 50))
        for page in range(4 if limit > 20 else 1):
            config, search, page_edges = self._search(
                retailer, term, page_size, after=page * page_size
            )
            edges.extend(page_edges)
            total = search.get("products", {}).get("pageInfo", {}).get("totalCount")
            if len(page_edges) < page_size or (isinstance(total, int) and len(edges) >= total):
                break
        return self.parse_search(config, edges, term, limit)

    def parse_search(self, config, edges, term, limit):
        seller = str(config["seller"])
        candidates = []
        seen = set()
        for edge in edges:
            product = edge.get("node") if isinstance(edge, dict) else None
            if not isinstance(product, dict):
                continue
            product_id = str(product.get("id") or "").strip()
            sku = str(product.get("sku") or product_id).strip()
            name = str(product.get("name") or "").strip()
            offers, offer = self._offer_for_store(product, seller)
            if not product_id or not sku or not name or product_id in seen or offer is None:
                continue
            seen.add(product_id)
            brand = product.get("brand")
            if isinstance(brand, dict):
                brand = brand.get("name") or brand.get("brandName") or ""
            price = _decimal(offer.get("price"))
            list_price = _decimal(offer.get("listPrice"))
            regular_price = list_price if price and list_price and list_price >= price else price
            gtin = normalize_gtin(str(product.get("gtin") or ""))
            candidates.append(
                Candidate(
                    external_id=product_id,
                    external_sku=sku,
                    external_gtin=gtin,
                    name=name,
                    brand=str(brand or "").strip(),
                    measure=str(product.get("measurementUnit") or ""),
                    product_url=self._product_url(product),
                    observed_price=regular_price,
                    evidence={
                        **image_evidence(product),
                        "identity_source": "ProductsQuery GraphQL",
                        "seller": seller,
                        "postal_code": config["postal_code"],
                        "sales_channel": config["sales_channel"],
                        "region_id": config["region_id"],
                        "minimum_quantity": int(offer.get("minQuantity") or 1),
                        "promotional_price": str(price)
                        if price and regular_price and price < regular_price
                        else "",
                        "bulk_offers": [
                            {
                                "minimum_quantity": int(item.get("minQuantity") or 1),
                                "price": str(_decimal(item.get("price"))),
                            }
                            for item in offers
                            if int(item.get("minQuantity") or 1) > 1
                            and _decimal(item.get("price")) is not None
                        ],
                    },
                )
            )
        return candidates if limit is None else rank_search_candidates(candidates, term, limit)

    def candidate_from_url(self, retailer, product_url: str) -> Candidate:
        parts = urlsplit(product_url)
        if parts.hostname != "www.atacadao.com.br" or not self.product_path.fullmatch(parts.path):
            raise FormatChanged("Informe uma página de produto do Atacadão.")
        term = parts.path.split("/")[1].replace("-", " ")
        config, _, edges = self._search(retailer, term, 50, after=0)
        for row in self.parse_search(config, edges, term, None):
            if urlsplit(row.product_url).path == parts.path:
                return row
        raise IdentityMismatch("A URL não foi confirmada na oferta unitária de Marília.")

    def collect_by_key(self, retailer, mapping):
        name = getattr(mapping, "catalog_name", "") or ""
        short_name = re.sub(r"\s+preço por (?:quilo|kg).*", "", name, flags=re.I).strip()
        queries = dict.fromkeys(
            filter(
                None,
                [
                    f"sku.id:{mapping.external_sku or mapping.external_id}",
                    short_name,
                    name,
                    mapping.external_sku,
                ],
            )
        )
        product = None
        for query in queries:
            for offset in range(0, 200, 50):
                config, search, edges = self._search(retailer, query, 50, after=offset)
                product = next(
                    (
                        edge["node"]
                        for edge in edges
                        if isinstance(edge, dict)
                        and isinstance(edge.get("node"), dict)
                        and str(edge["node"].get("id") or "") == mapping.external_id
                    ),
                    None,
                )
                total = search.get("products", {}).get("pageInfo", {}).get("totalCount")
                if product or len(edges) < 50 or (isinstance(total, int) and offset + 50 >= total):
                    break
            if product:
                break
        if not product:
            raise IdentityMismatch("A busca por SKU do Atacadão não confirmou o ID mapeado.")
        seller = str(config["seller"])
        offers, offer = self._offer_for_store(product, seller)
        if offer is None:
            raise FormatChanged("O produto não tem oferta por unidade na loja Atacadão Marília.")
        sku = str(product.get("sku") or product.get("id") or "")
        if sku != mapping.external_sku:
            raise IdentityMismatch("O SKU atual do Atacadão divergiu do vínculo confirmado.")
        name = str(product.get("name") or "").strip()
        price = _decimal(offer.get("price"))
        list_price = _decimal(offer.get("listPrice"))
        if not name or price is None or price <= 0:
            raise FormatChanged("A busca por SKU do Atacadão não retornou preço positivo.")
        brand = product.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name") or brand.get("brandName") or ""
        bulk_offers = tuple(
            {
                "minimum_quantity": int(item.get("minQuantity") or 1),
                "price": str(_decimal(item.get("price"))),
            }
            for item in offers
            if int(item.get("minQuantity") or 1) > 1 and _decimal(item.get("price")) is not None
        )
        return PriceQuote(
            external_id=str(product.get("id") or ""),
            external_sku=sku,
            external_gtin=normalize_gtin(str(product.get("gtin") or "")),
            name=name,
            brand=str(brand or "").strip(),
            measure=str(product.get("measurementUnit") or ""),
            regular_price=list_price if list_price and list_price >= price else price,
            promotional_price=price if list_price and list_price > price else None,
            club_price=None,
            sale_unit=_unit_of_measurement(product.get("measurementUnit")),
            availability="disponivel",
            product_url=self._product_url(product),
            quantity_offer=bulk_offers,
            evidence={
                "identity_source": "ProductsQuery SKU search",
                "price_source": "seller_offer.price",
                "seller": seller,
                "postal_code": config["postal_code"],
                "sales_channel": config["sales_channel"],
                "region_id": config["region_id"],
                "minimum_quantity": int(offer.get("minQuantity") or 1),
                "bulk_offers": list(bulk_offers),
            },
        )


class UnverifiedConnector:
    HOSTS = {
        "lider": frozenset({"www.smlider.com.br"}),
        "tauste": frozenset({"tauste.com.br", "www.tauste.com.br"}),
        "confianca": frozenset({"www.confianca.com.br"}),
        "atacadao": frozenset({"www.atacadao.com.br"}),
    }

    def __init__(self, key: str):
        self.key = key
        self.allowed_hosts = self.HOSTS.get(key, frozenset())

    def search_candidates(self, retailer, term: str, limit: int = 20):
        raise ConnectorUnverified(f"O conector {self.key} aguarda validação pública.")

    def collect_by_key(self, retailer, mapping):
        raise ConnectorUnverified(f"A coleta por chave do conector {self.key} não foi validada.")


def get_connector(key: str):
    if key == "pompeia":
        return PompeiaConnector()
    if key == "confianca":
        return ConfiancaConnector()
    if key == "atacadao":
        return AtacadaoConnector()
    if key == "lider":
        return LiderConnector()
    if key == "tauste":
        mode = os.getenv("TAUSTE_MODE", "feed")
        if mode == "public":
            if os.getenv("TAUSTE_PUBLIC_AUTHORIZED") != "1":
                raise ConnectorUnverified(
                    "Falta verificar a permissão de acesso público do Tauste."
                )
            return TausteConnector()
        if mode != "feed":
            raise ValueError("TAUSTE_MODE deve ser feed ou public.")
        from .tauste_feed import TausteFeed

        return TausteFeed()
    return UnverifiedConnector(key)


def _decimal(value) -> Decimal | None:
    if isinstance(value, Decimal):
        return value
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).replace(",", "."))
    except Exception:
        return None


def _is_enabled(value) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "sim"}


def _pompeia_envelope(body: bytes) -> dict[str, object]:
    try:
        envelope = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise FormatChanged("A API da Pompéia não retornou JSON válido.") from error
    if not isinstance(envelope, dict) or envelope.get("cod") != 100:
        raise FormatChanged("A API da Pompéia retornou um envelope não reconhecido.")
    result = envelope.get("return")
    if not isinstance(result, dict):
        raise FormatChanged("A API da Pompéia não retornou os dados esperados.")
    return result


def _jsonld_products(body: bytes) -> list[dict[str, object]]:
    parser = JsonLdParser()
    parser.feed(body.decode("utf-8", "replace"))
    products = []

    def collect(value):
        if isinstance(value, dict):
            kind = value.get("@type")
            if kind == "Product" or isinstance(kind, list) and "Product" in kind:
                products.append(value)
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    for block in parser.blocks:
        try:
            collect(json.loads(block))
        except (json.JSONDecodeError, TypeError):
            continue
    unique = {}
    for product in products:
        key = str(product.get("productId") or product.get("sku") or product.get("@id") or "")
        if key:
            unique.setdefault(key, product)
    return list(unique.values())


def _lider_product_state(source: str, expected_id: str) -> dict[str, object] | None:
    decoder = json.JSONDecoder()
    marker = "self.__next_f.push([1,"
    pieces = []
    cursor = 0
    while True:
        index = source.find(marker, cursor)
        if index < 0:
            break
        payload_start = index + len(marker)
        try:
            piece, _ = decoder.raw_decode(source, payload_start)
        except json.JSONDecodeError:
            cursor = payload_start
            continue
        if isinstance(piece, str):
            pieces.append(piece)
        cursor = payload_start + 1
    normalized = "".join(pieces)
    needle = '"__typename":"EcommerceProduct"'
    cursor = 0
    while True:
        index = normalized.find(needle, cursor)
        if index < 0:
            return None
        start = normalized.rfind("{", 0, index)
        if start < 0:
            cursor = index + len(needle)
            continue
        try:
            product, _ = decoder.raw_decode(normalized, start)
        except json.JSONDecodeError:
            cursor = index + len(needle)
            continue
        if isinstance(product, dict) and str(product.get("modelId")) == expected_id:
            return product
        cursor = index + len(needle)


def _tauste_product_state(source: str) -> dict[str, object] | None:
    marker = "magentoStorefrontEvents.context.setProduct("
    start = source.find(marker)
    if start < 0:
        return None
    start += len(marker)
    try:
        state, _ = json.JSONDecoder().raw_decode(source, start)
    except json.JSONDecodeError:
        return None
    return state if isinstance(state, dict) else None
