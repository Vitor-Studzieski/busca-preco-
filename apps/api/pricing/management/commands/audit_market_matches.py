"""Read-only, resumable search and identity audit for each product/store pair."""

import csv
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote as urlquote

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from rapidfuzz.fuzz import token_sort_ratio

from pricing.auto_mapping import _name_match_text, assess_candidate, strict_catalog_identity
from pricing.connectors import AccessLimited, ConnectorError, get_connector
from pricing.models import ListItem, ProductEAN, ProductList, Retailer
from pricing.normalization import MEASURE_TOKEN_RE, hard_match_veto, normalize_description
from pricing.search_aliases import catalog_search_terms


def search_terms(product):
    description = product.description
    core = _name_match_text(description)
    measures = " ".join(MEASURE_TOKEN_RE.findall(description))
    preferred = f"{core} {measures}".strip()
    aliases = catalog_search_terms(description)
    terms = [preferred, *aliases, normalize_description(description)]
    return list(dict.fromkeys(term for term in terms if len(term) >= 3))[:2]


class Command(BaseCommand):
    help = "Audita cada produto em cada unidade, sem alterar vínculos ou preços."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, default=1)
        parser.add_argument("--output", required=True)
        parser.add_argument("--workers", type=int, default=4)
        parser.add_argument("--retailer", action="append", default=[])
        parser.add_argument("--resume", action="store_true")
        parser.add_argument("--retry-failed", action="store_true")

    def handle(self, *args, **options):
        try:
            product_list = ProductList.objects.get(pk=options["list_id"], archived=False)
        except ProductList.DoesNotExist as exc:
            raise CommandError("Lista ativa não encontrada.") from exc
        items = list(
            ListItem.objects.filter(product_list=product_list, active=True, product__active=True)
            .select_related("product")
            .order_by("position", "id")
        )
        retailers = list(Retailer.objects.filter(active=True).order_by("order"))
        if options["retailer"]:
            retailers = [r for r in retailers if r.slug in options["retailer"]]
        owners = dict(ProductEAN.objects.values_list("gtin14", "product_id"))
        output = Path(options["output"])
        output.mkdir(parents=True, exist_ok=True)
        blocked = {}
        lock = threading.Lock()
        local = threading.local()
        workers = max(1, min(options["workers"], 8))
        all_rows = []

        def inspect(item, retailer):
            product = item.product
            row = {
                "ordem": item.position,
                "erp": product.erp_code,
                "origem": product.description,
                "mercado": retailer.slug,
                "resultado": "",
                "motivo": "",
                "consultas": [],
                "produto": "",
                "sku": "",
                "gtin": "",
                "preco": "",
                "url": "",
                "alternativas": [],
            }
            key = retailer.connector_key
            with lock:
                pause = blocked.get(key)
            if pause:
                row.update(resultado="Acesso bloqueado", motivo=pause)
                return row
            try:
                if not hasattr(local, "connectors"):
                    local.connectors = {}
                connector = local.connectors.setdefault(key, get_connector(key))
                mapping = SimpleNamespace(
                    product=product,
                    product_id=product.pk,
                    retailer=retailer,
                    retailer_id=retailer.pk,
                    _gtin_owners=owners,
                )
                candidates = {}
                matches = {}
                for term in search_terms(product):
                    row["consultas"].append(term)
                    if key in {"pompeia", "confianca"}:
                        found = connector.search_candidates(
                            retailer, term, limit=20, ranking_term=product.description
                        )
                    else:
                        found = connector.search_candidates(retailer, term, limit=20)
                    for candidate in found:
                        ident = (candidate.external_id, candidate.product_url)
                        candidates[ident] = candidate
                        probe = SimpleNamespace(
                            **candidate.__dict__,
                            dismissed=False,
                            product_id=product.pk,
                            retailer_id=retailer.pk,
                            generated_at=timezone.now(),
                        )
                        if assess_candidate(mapping, probe):
                            matches[ident] = candidate
                    if len(matches) == 1:
                        break
                ranked = sorted(
                    candidates.values(),
                    key=lambda c: token_sort_ratio(
                        _name_match_text(product.description), _name_match_text(c.name)
                    ),
                    reverse=True,
                )
                row["alternativas"] = [
                    {"nome": c.name, "sku": c.external_sku, "url": c.product_url}
                    for c in ranked[:3]
                ]
                if len(matches) != 1:
                    row.update(
                        resultado="Ambíguo" if matches else "Sem correspondência estrita",
                        motivo="Mais de um ID compatível."
                        if matches
                        else "Nenhum resultado com identidade e medida completas.",
                    )
                    return row
                candidate = next(iter(matches.values()))
                target = SimpleNamespace(
                    external_id=candidate.external_id,
                    external_sku=candidate.external_sku,
                    external_gtin=candidate.external_gtin,
                    product_url=candidate.product_url,
                    catalog_name=candidate.name,
                    catalog_brand=candidate.brand,
                    catalog_measure=candidate.measure,
                    evidence={"candidate_evidence": candidate.evidence},
                )
                row.update(
                    produto=candidate.name,
                    sku=candidate.external_sku,
                    gtin=candidate.external_gtin,
                    url=candidate.product_url,
                )
                quote = connector.collect_by_key(retailer, target)
                name = quote.name
                from pricing.normalization import parse_measurements

                if parse_measurements(name)["amount"] is None and quote.measure:
                    name += " " + quote.measure
                if (
                    quote.external_id != candidate.external_id
                    or (candidate.external_sku and quote.external_sku != candidate.external_sku)
                    or not strict_catalog_identity(product.description, name)
                    or hard_match_veto(
                        {"description": product.description, "brand": product.brand},
                        {"name": quote.name, "brand": quote.brand, "measure": quote.measure},
                    )
                ):
                    row.update(
                        resultado="Detalhe divergente", motivo="Identidade do detalhe não coincide."
                    )
                    return row
                row.update(
                    resultado="Confirmado no detalhe",
                    motivo="Identidade e medida compatíveis.",
                    produto=quote.name,
                    preco=str(quote.regular_price or ""),
                    url=quote.product_url or candidate.product_url,
                )
            except AccessLimited as exc:
                with lock:
                    blocked[key] = f"HTTP {exc.http_status}: {exc}"
                row.update(resultado="Acesso bloqueado", motivo=blocked[key])
            except ConnectorError as exc:
                row.update(resultado="Fonte indisponível", motivo=f"{exc.code}: {exc}")
            except Exception as exc:
                row.update(resultado="Erro de consulta", motivo=f"{type(exc).__name__}: {exc}")
            return row

        jobs = [(item, retailer) for item in items for retailer in retailers]
        partial = output / "resultados.jsonl"
        if options["resume"] and partial.exists():
            with partial.open(encoding="utf-8") as stream:
                all_rows = [json.loads(line) for line in stream if line.strip()]
            if options["retry_failed"]:
                all_rows = [
                    row
                    for row in all_rows
                    if not (
                        row["resultado"] in {"Erro de consulta", "Detalhe divergente"}
                        or (
                            row["resultado"] == "Sem correspondência estrita"
                            and any(
                                strict_catalog_identity(row["origem"], alternative["nome"])
                                for alternative in row["alternativas"]
                            )
                        )
                        or (
                            row["resultado"] == "Fonte indisponível"
                            and row["motivo"].split(":", 1)[0]
                            in {"timeout", "network_unavailable", "format_changed"}
                        )
                    )
                ]
                with partial.open("w", encoding="utf-8") as stream:
                    for row in all_rows:
                        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            done = {(row["erp"], row["mercado"]) for row in all_rows}
            jobs = [
                (item, retailer)
                for item, retailer in jobs
                if (item.product.erp_code, retailer.slug) not in done
            ]
        # Each connector enforces its existing per-host request interval.
        with partial.open("a" if options["resume"] else "w", encoding="utf-8") as stream:
            with ThreadPoolExecutor(max_workers=workers * max(1, len(retailers))) as pool:
                futures = [pool.submit(inspect, item, retailer) for item, retailer in jobs]
                for future in as_completed(futures):
                    row = future.result()
                    all_rows.append(row)
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                    if len(all_rows) % 100 == 0:
                        self.stdout.write(
                            f"{len(all_rows)}/{len(items) * len(retailers)} consultados"
                        )
                        self.stdout.flush()
        fields = [
            "ordem",
            "erp",
            "origem",
            "mercado",
            "resultado",
            "motivo",
            "produto",
            "sku",
            "gtin",
            "preco",
            "url",
            "consultas",
            "alternativas",
        ]
        # Recheck saved results with the current rules when resuming an audit.
        for row in all_rows:
            if row["resultado"] == "Confirmado no detalhe" and not strict_catalog_identity(
                row["origem"], row["produto"]
            ):
                row.update(
                    resultado="Revisar apresentação",
                    motivo="O detalhe não confirma toda a apresentação descrita na origem.",
                    preco="",
                )
            if (
                row["mercado"] == "pompeia-l02"
                and row["resultado"] == "Confirmado no detalhe"
                and not row["url"]
            ):
                row["url"] = "https://onlinesim.com.br/pompeia/search/" + urlquote(
                    row["produto"], safe=""
                )
        temporary = partial.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            for row in all_rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        temporary.replace(partial)
        with (output / "auditoria.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, delimiter=";")
            writer.writeheader()
            for row in sorted(all_rows, key=lambda r: (r["mercado"], r["ordem"])):
                writer.writerow(
                    {
                        **row,
                        "consultas": " | ".join(row["consultas"]),
                        "alternativas": json.dumps(row["alternativas"], ensure_ascii=False),
                    }
                )
        self.stdout.write(f"Auditoria concluída: {len(all_rows)} combinações.")
