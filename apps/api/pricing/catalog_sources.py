import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from .connectors import Candidate, ConnectorError, get_connector
from .connectors.tauste_feed import load_feed


@dataclass(frozen=True)
class CatalogPage:
    items: list[Candidate]
    cursor: dict
    complete: bool
    reason: str = ""
    requests: int = 0


class CatalogSource:
    def __init__(self, retailer, connector=None):
        self.retailer = retailer
        self.connector = connector or get_connector(retailer.connector_key)

    def search(self, term):
        if self.retailer.connector_key == "confianca":
            raise ConnectorError("Busca proibida por robots.txt. Consulte o catálogo e o detalhe.")
        return self.connector.search_candidates(self.retailer, term, limit=50)

    def search_unit(self, term):
        if self.retailer.connector_key == "tauste" and hasattr(
            self.connector, "search_unit_candidates"
        ):
            return self.connector.search_unit_candidates(self.retailer, term)
        return self.search(term)

    def iter_catalog(self, cursor=None):
        cursor = cursor or {}
        key = self.retailer.connector_key
        if cursor.get("strategy") == "terms":
            yield from self._queries(cursor)
            return
        if key == "tauste" and not hasattr(self.connector, "search_unit_candidates"):
            yield from self._queries(cursor)
            return
        if key == "tauste":
            rows = load_feed()
            yield CatalogPage(
                [
                    Candidate(
                        q.external_id,
                        q.external_sku,
                        q.external_gtin,
                        q.name,
                        q.brand,
                        q.measure,
                        q.product_url,
                        q.regular_price,
                        q.evidence,
                    )
                    for q in rows.values()
                ],
                {"done": True},
                True,
            )
        elif key in {"lider", "confianca"}:
            yield from self._sitemaps(cursor)
        elif key in {"pompeia", "atacadao"}:
            yield from self._queries(cursor, paginated=key == "atacadao")
        else:
            raise ConnectorError("Fonte de catálogo não disponível.")

    def _queries(self, cursor, *, paginated=False):
        from .models import MasterProduct
        from .normalization import normalize_description

        terms = list(
            dict.fromkeys(
                normalize_description(name)
                for name in MasterProduct.objects.filter(active=True)
                .order_by("erp_code")
                .values_list("description", flat=True)
            )
        )
        end = min(int(cursor.get("end_term", len(terms))), len(terms))
        boundary = {"end_term": end} if "end_term" in cursor else {}
        for index in range(int(cursor.get("term", 0)), end):
            if self.retailer.connector_key == "lider":
                from .connectors.retailers import LIDER_SEARCH_PAGE_SIZE

                page_number = int(cursor.get("page", 1)) if index == cursor.get("term", 0) else 1
                items = self.connector.catalog_search_page(self.retailer, terms[index], page_number)
                signature = ",".join(item.external_id for item in items)
                repeated = page_number > 1 and signature == cursor.get("signature")
                more = len(items) >= LIDER_SEARCH_PAGE_SIZE and not repeated
                position = {"strategy": "terms", "term": index if more else index + 1, **boundary}
                if more:
                    position.update(page=page_number + 1, signature=signature)
                yield CatalogPage(
                    [] if repeated else items,
                    position,
                    False,
                    "paginacao_repetida" if repeated else "varredura_por_termos",
                    1,
                )
            elif paginated:
                offset = int(cursor.get("offset", 0)) if index == cursor.get("term", 0) else 0
                config, response, edges = self.connector._search(
                    self.retailer, terms[index], 50, after=offset
                )
                items = self.connector.parse_search(config, edges, terms[index], 50)
                total = response.get("products", {}).get("pageInfo", {}).get("totalCount")
                signature = ",".join(item.external_id for item in items)
                if offset and signature and signature == cursor.get("signature"):
                    yield CatalogPage([], {"done": True}, False, "paginacao_repetida", 1)
                    return
                more = len(edges) == 50 and (not isinstance(total, int) or offset + 50 < total)
                position = (
                    {"term": index, "offset": offset + 50, "signature": signature, **boundary}
                    if more
                    else {"term": index + 1, **boundary}
                )
                yield CatalogPage(items, position, False, "varredura_por_termos", 1)
            else:
                items = (
                    self.connector.search_candidates(self.retailer, terms[index], limit=None)
                    if self.retailer.connector_key == "pompeia"
                    else self.search(terms[index])
                )
                yield CatalogPage(
                    items,
                    {"term": index + 1, "strategy": "terms", **boundary},
                    False,
                    "varredura_por_termos",
                    1,
                )
        yield CatalogPage(
            [], {"term": end, "done": True, **boundary}, False, "cobertura_limitada_a_termos"
        )

    def _sitemaps(self, cursor):
        key = self.retailer.connector_key
        host = "www.smlider.com.br" if key == "lider" else "www.confianca.com.br"
        body, _, _ = self.connector.http.get(f"https://{host}/sitemap.xml", max_bytes=32 << 20)
        root = ET.fromstring(body)
        locations = [
            node.text.strip()
            for node in root.iter()
            if node.tag.rsplit("}", 1)[-1] == "loc" and node.text
        ]
        if root.tag.endswith("sitemapindex"):
            if key == "confianca":
                locations = [
                    url for url in locations if url == f"https://{host}/marilia/productSitemap.xml"
                ]
            else:
                locations = [
                    url
                    for url in locations
                    if urlsplit(url).hostname == host
                    and re.fullmatch(r"/sitemap/product-\d+\.xml", urlsplit(url).path)
                ]
            if not locations and key == "confianca":
                raise ConnectorError("Mapa da unidade ausente.")
            if not locations:
                yield from self._queries({"strategy": "terms"})
                return
            maps = locations
        else:
            maps = []
        found = int(cursor.get("found", 0))
        for index in range(int(cursor.get("map", 0)), len(maps) or 1):
            if maps:
                body, _, _ = self.connector.http.get(maps[index], max_bytes=32 << 20)
                root = ET.fromstring(body)
                locations = [
                    node.text.strip()
                    for node in root.iter()
                    if node.tag.rsplit("}", 1)[-1] == "loc" and node.text
                ]
            items = []
            for url in locations:
                parts = urlsplit(url)
                if parts.scheme != "https" or parts.hostname != host:
                    continue
                if key == "lider":
                    store = str(self.retailer.public_config.get("store_path", "")).strip("/")
                    match = re.fullmatch(rf"/{re.escape(store)}/produto/m/(.+)-(\d+)", parts.path)
                else:
                    match = re.fullmatch(r"/marilia/p/([^/]+)/(\d+)", parts.path)
                if match:
                    slug, ident = match.groups()
                    items.append(
                        Candidate(
                            ident,
                            "",
                            "",
                            unquote(slug).replace("-", " "),
                            "",
                            "",
                            url,
                            evidence={"provisional": True},
                        )
                    )
            found += len(items)
            yield CatalogPage(items, {"map": index + 1, "found": found}, False, "mapa_publico", 1)
        if not found and key == "lider":
            yield from self._queries({"strategy": "terms"})
            return
        yield CatalogPage(
            [],
            {"map": len(maps) or 1, "done": True},
            False,
            "sitemap_sem_prova_de_completude" if found else "mapa_da_unidade_ausente",
        )

    def fetch_detail(self, mapping):
        return self.connector.collect_by_key(self.retailer, mapping)
