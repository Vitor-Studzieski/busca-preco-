"""Apply reviewed V3 evidence. Defaults to a dry run and preserves existing decisions."""

import glob
import json
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from pricing.audit import record_audit
from pricing.management.commands.recuperar_precos_v3 import compatible, exact_identity
from pricing.models import CurrentPrice, Mapping, PriceObservation


class Command(BaseCommand):
    help = "Publica evidências V3 válidas, preservando decisões anteriores."

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="Padrão dos arquivos JSONL")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        rows = {}
        offers = defaultdict(set)
        for path in sorted(glob.glob(options["input"])):
            with open(path, encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    key = (row["erp"], row["filial"])
                    rows[key] = row
                    if row.get("oferta"):
                        offers[(key[1], row["oferta"]["id_externo"])].add(key[0])
        counts = defaultdict(int)
        for (erp, slug), row in rows.items():
            offer = row.get("oferta")
            if not offer or row["status"] not in {
                "exato",
                "similar",
                "exato_estoque_desconhecido",
                "similar_estoque_desconhecido",
            }:
                counts["sem_oferta_publicavel"] += 1
                continue
            if len(offers[(slug, offer["id_externo"])]) > 1:
                counts["colisao"] += 1
                continue
            with transaction.atomic():
                mapping = (
                    Mapping.objects.select_for_update()
                    .select_related("product", "retailer")
                    .filter(product__erp_code=erp, retailer__slug=slug)
                    .first()
                )
                if (
                    not mapping
                    or offer.get("filial") != slug
                    or not offer.get("correspondencia_validada")
                ):
                    counts["evidencia_invalida"] += 1
                    continue
                if (
                    mapping.method == Mapping.Method.MANUAL
                    or mapping.confirmed_by_id
                    or mapping.status in {Mapping.Status.REJECTED, Mapping.Status.NOT_SOLD}
                ):
                    counts["decisao_preservada"] += 1
                    continue
                try:
                    observed = parse_datetime(offer["consultado_em"])
                    price = Decimal(offer["preco"])
                    valid = (
                        observed
                        and timezone.is_aware(observed)
                        and timezone.now() - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
                        <= observed
                        <= timezone.now()
                        and price.is_finite()
                        and price > 0
                    )
                except (ValueError, KeyError, TypeError, InvalidOperation):
                    valid = False
                if not valid:
                    counts["evidencia_vencida_ou_invalida"] += 1
                    continue
                exact = row["status"].startswith("exato")
                check = exact_identity if exact else compatible
                if not check(mapping.product.description, offer["nome"]):
                    counts["identidade_divergente"] += 1
                    continue
                if (
                    not exact
                    and mapping.status == Mapping.Status.CONFIRMED
                    and mapping.equivalence == Mapping.Equivalence.EXACT
                    and mapping.external_id == offer["id_externo"]
                ):
                    counts["exato_preservado"] += 1
                    continue
                if (
                    exact
                    and mapping.status == Mapping.Status.CONFIRMED
                    and mapping.external_id != offer["id_externo"]
                ):
                    counts["vinculo_preservado"] += 1
                    continue
                current = (
                    CurrentPrice.objects.filter(mapping=mapping)
                    .select_related("observation")
                    .first()
                )
                if (
                    exact
                    and current
                    and current.is_fresh
                    and current.observation.availability == "disponivel"
                ):
                    counts["preco_vigente_preservado"] += 1
                    continue
                if exact and current and current.observation.regular_price:
                    previous = current.observation.regular_price
                    if abs(price - previous) / previous >= Decimal("0.40"):
                        counts["variacao_preco_revisar"] += 1
                        continue
                if not options["apply"]:
                    counts["proposta_" + row["status"]] += 1
                    continue
                before = {
                    "status": mapping.status,
                    "id_externo": mapping.external_id,
                    "nome": mapping.catalog_name,
                    "auto_match": mapping.evidence.get("auto_match"),
                    "correlacao_auditada": mapping.evidence.get("correlacao_auditada"),
                }
                evidence = dict(mapping.evidence)
                history = list(evidence.get("recuperacao_v3_historico", []))
                history.append(
                    {
                        "registrado_em": timezone.now().isoformat(),
                        "anterior": before,
                        "oferta": offer,
                        "status": row["status"],
                    }
                )
                evidence["recuperacao_v3_historico"] = history
                if row["status"].endswith("estoque_desconhecido"):
                    evidence["oferta_estoque_desconhecido"] = {
                        **offer,
                        "tipo": "exato" if exact else "similar",
                    }
                    counts["estoque_desconhecido"] += 1
                elif not exact:
                    evidence["correlacao_auditada"] = {**offer, "tipo": "correlato"}
                    counts["similar"] += 1
                else:
                    evidence.pop("auto_match", None)
                    evidence.pop("candidate_evidence", None)
                    if mapping.external_id != offer["id_externo"]:
                        mapping.catalog_item = None
                    mapping.status = Mapping.Status.CONFIRMED
                    mapping.equivalence = Mapping.Equivalence.EXACT
                    mapping.method = Mapping.Method.AUTOMATIC
                    mapping.external_id = offer["id_externo"]
                    mapping.external_sku = ""
                    mapping.external_gtin = ""
                    mapping.catalog_name = offer["nome"]
                    mapping.catalog_brand = ""
                    mapping.catalog_measure = ""
                    mapping.product_url = offer.get("url", "")
                    mapping.confirmed_at = observed
                    mapping.last_validated_at = observed
                    observation = PriceObservation.objects.create(
                        mapping=mapping,
                        observed_at=observed,
                        regular_price=price,
                        sale_unit=offer.get("unidade", ""),
                        availability="disponivel",
                        catalog_name=offer["nome"],
                        product_url=offer.get("url", ""),
                    )
                    mapping.status = Mapping.Status.CONFIRMED
                    mapping.save()
                    CurrentPrice.objects.update_or_create(
                        mapping=mapping, defaults={"observation": observation}
                    )
                    counts["exato"] += 1
                mapping.evidence = evidence
                mapping.save(update_fields=["evidence", "updated_at"])
                record_audit(
                    None,
                    "recuperacao.v3",
                    mapping,
                    before=before,
                    after={"status": row["status"], "oferta": offer},
                )
        self.stdout.write(json.dumps(dict(counts), ensure_ascii=False, indent=2))
