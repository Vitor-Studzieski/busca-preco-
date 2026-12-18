import json
import os
from types import SimpleNamespace

import httpx
from django.core.management.base import BaseCommand
from django.utils import timezone

from pricing.catalog_engine import retrieve_candidates
from pricing.comparison import comparable_observation
from pricing.connectors import AccessLimited, ConnectorError, get_connector
from pricing.models import ListItem, Mapping, Retailer
from pricing.normalization import normalize_description


def classify(endpoint, rows):
    schema = {
        "type": "object",
        "properties": {
            "resultados": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "par": {"type": "integer", "enum": [row["par"] for row in rows]},
                        "opcao": {"type": "integer", "enum": [-1, 0, 1, 2, 3]},
                        "tipo": {
                            "type": "string",
                            "enum": ["exato", "correlato", "parecido", "nenhum"],
                        },
                    },
                    "required": ["par", "opcao", "tipo"],
                    "additionalProperties": False,
                },
                "minItems": len(rows),
                "maxItems": len(rows),
            }
        },
        "required": ["resultados"],
        "additionalProperties": False,
    }
    response = httpx.post(
        endpoint,
        json={
            "model": "llama",
            "temperature": 0,
            "max_tokens": 320,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "correlacao", "strict": True, "schema": schema},
            },
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Compare produtos de supermercado. Escolha uma opção para cada par. "
                        "Exato exige mesma marca, variante, medida e embalagem. "
                        "Correlato é mesma família com diferença relevante. "
                        "Parecido é substituto semelhante. Use opcao -1 para nenhum. "
                        "Responda apenas com o JSON de resultados de todos os pares."
                    ),
                },
                {"role": "user", "content": json.dumps(rows, ensure_ascii=False)},
            ],
        },
        timeout=httpx.Timeout(120, connect=5),
        trust_env=False,
    )
    response.raise_for_status()
    return json.loads(response.json()["choices"][0]["message"]["content"])["resultados"]


class Command(BaseCommand):
    help = "Compara a lista com candidatos usando Llama e registra sugestões separadas."

    def add_arguments(self, parser):
        parser.add_argument("--list-id", type=int, default=1)
        parser.add_argument("--batch", type=int, default=4)
        parser.add_argument("--limit", type=int)
        parser.add_argument("--resume", action="store_true")

    def handle(self, *args, **options):
        endpoint = os.getenv("BUSCA_LLM_URL", "http://inference:8080/v1/chat/completions")
        products = list(
            ListItem.objects.filter(
                product_list_id=options["list_id"], active=True, product__active=True
            )
            .select_related("product")
            .order_by("position", "id")
        )
        markets = list(Retailer.objects.filter(active=True).order_by("id"))
        batch = []
        for item in products:
            for market in markets:
                mapping, _ = Mapping.objects.get_or_create(product=item.product, retailer=market)
                if (
                    options["resume"]
                    and mapping.evidence.get("correlacao_llama", {}).get("versao") == 3
                ):
                    continue
                if options["limit"] and mapping.pk and self.processed >= options["limit"]:
                    return
                candidates = list(
                    mapping.product.candidates.filter(retailer=market, dismissed=False).order_by(
                        "-score"
                    )[:4]
                )
                if not candidates and market.verified:
                    candidates = retrieve_candidates(item.product, market, limit=4)
                if mapping.status == Mapping.Status.CONFIRMED and mapping.external_id:
                    linked = SimpleNamespace(
                        external_id=mapping.external_id,
                        external_sku=mapping.external_sku,
                        name=mapping.catalog_name,
                        brand=mapping.catalog_brand,
                        measure=mapping.catalog_measure,
                        product_url=mapping.product_url,
                    )
                    candidates = [
                        linked,
                        *[c for c in candidates if c.external_id != linked.external_id],
                    ][:4]
                batch.append((mapping, candidates))
                self.processed += 1
                if len(batch) >= max(1, min(options["batch"], 4)):
                    self.process_batch(endpoint, batch)
                    batch = []
        if batch:
            self.process_batch(endpoint, batch)

    processed = 0
    blocked_markets = set()

    def process_batch(self, endpoint, batch):
        prompt = [
            {
                "par": m.pk,
                "produto": m.product.description,
                "opcoes": [
                    {
                        "opcao": i,
                        "nome": c.name,
                        "marca": c.brand,
                        "medida": getattr(c, "measure", ""),
                    }
                    for i, c in enumerate(candidates)
                ],
            }
            for m, candidates in batch
            if candidates
        ]
        decisions = {}
        if prompt:
            try:
                results = classify(endpoint, prompt)
                decisions = {r["par"]: r for r in results if isinstance(r, dict) and "par" in r}
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                self.stderr.write(f"Falha Llama: {type(error).__name__}")
            for row in prompt:
                if row["par"] in decisions:
                    continue
                try:
                    results = classify(endpoint, [row])
                    match = next((r for r in results if r.get("par") == row["par"]), None)
                    if match:
                        decisions[row["par"]] = match
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                    continue
        for mapping, candidates in batch:
            result = decisions.get(mapping.pk, {})
            index = result.get("opcao", -1)
            kind = result.get("tipo", "nenhum")
            if (
                not isinstance(index, int)
                or not 0 <= index < len(candidates)
                or kind not in {"exato", "correlato", "parecido"}
            ):
                index, kind = -1, "nenhum"
            suggestion = {
                "versao": 3,
                "modelo": "llama",
                "tipo": kind,
                "motivo": str(result.get("motivo", ""))[:240],
                "avaliado_em": timezone.now().isoformat(),
            }
            if candidates and not result:
                suggestion.update(versao=0, motivo="Llama indisponível ou resposta inválida.")
            if (
                candidates
                and mapping.status == Mapping.Status.CONFIRMED
                and mapping.equivalence == Mapping.Equivalence.EXACT
                and candidates[0].external_id == mapping.external_id
                and comparable_observation(mapping)
            ):
                index, kind = 0, "exato"
                suggestion.update(tipo=kind, motivo="Vínculo exato previamente validado.")
            if index >= 0:
                candidate = candidates[index]
                if kind == "exato" and not (
                    mapping.status == Mapping.Status.CONFIRMED
                    and mapping.external_id == candidate.external_id
                    and mapping.equivalence == Mapping.Equivalence.EXACT
                ):
                    kind = "correlato"
                    suggestion["tipo"] = kind
                suggestion.update(
                    nome=candidate.name,
                    url=candidate.product_url,
                    id_externo=candidate.external_id,
                    preco=None,
                )
                observation = comparable_observation(mapping)
                if observation and mapping.external_id == candidate.external_id:
                    suggestion.update(
                        preco=str(observation.regular_price),
                        unidade=observation.sale_unit,
                        consultado_em=observation.observed_at.isoformat(),
                    )
                elif mapping.retailer_id in self.blocked_markets:
                    suggestion["preco_status"] = "acesso_limitado"
                elif mapping.retailer.verified:
                    try:
                        key = SimpleNamespace(
                            external_id=candidate.external_id,
                            external_sku=candidate.external_sku,
                            external_gtin=getattr(candidate, "external_gtin", ""),
                            product_url=candidate.product_url,
                            catalog_name=candidate.name,
                            evidence={"candidate_evidence": getattr(candidate, "evidence", {})},
                        )
                        quote = get_connector(mapping.retailer.connector_key).collect_by_key(
                            mapping.retailer, key
                        )
                        if (
                            quote.external_id == candidate.external_id
                            and normalize_description(quote.name)
                            == normalize_description(candidate.name)
                            and quote.availability == "disponivel"
                            and quote.regular_price > 0
                        ):
                            suggestion.update(
                                preco=str(quote.regular_price),
                                unidade=quote.sale_unit,
                                consultado_em=timezone.now().isoformat(),
                            )
                        else:
                            suggestion["preco_status"] = (
                                "identidade_ou_disponibilidade_nao_confirmada"
                            )
                    except AccessLimited:
                        self.blocked_markets.add(mapping.retailer_id)
                        suggestion["preco_status"] = "acesso_limitado"
                    except ConnectorError as error:
                        suggestion["preco_status"] = error.code
            Mapping.objects.filter(pk=mapping.pk).update(
                evidence={**mapping.evidence, "correlacao_llama": suggestion}
            )
        self.stdout.write(f"Avaliados {self.processed} pares")
