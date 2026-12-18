import json
import os

from pricing.audit import record_audit
from pricing.management.commands.recuperar_precos_v3 import compatible, exact_identity
from pricing.models import Mapping

invalid = []
for mapping in Mapping.objects.exclude(evidence={}).select_related("product"):
    evidence = dict(mapping.evidence)
    history = evidence.get("recuperacao_v3_historico", [])
    if not history:
        continue
    for field in ("correlacao_auditada", "oferta_estoque_desconhecido"):
        offer = evidence.get(field)
        if not isinstance(offer, dict) or not any(
            h.get("oferta", {}).get("id_externo") == offer.get("id_externo") for h in history
        ):
            continue
        check = exact_identity if offer.get("tipo") == "exato" else compatible
        if check(mapping.product.description, offer.get("nome", "")):
            continue
        invalid.append(
            {
                "erp": mapping.product.erp_code,
                "filial": mapping.retailer_id,
                "campo": field,
                "nome": offer.get("nome"),
            }
        )
        if os.getenv("V3_APPLY") == "1":
            evidence.pop(field, None)
            record_audit(
                None,
                "recuperacao.v3.identidade_revisar",
                mapping,
                before={field: offer},
                after={"motivo": "Identidade incompatível"},
            )
    if evidence != mapping.evidence and os.getenv("V3_APPLY") == "1":
        mapping.evidence = evidence
        mapping.save(update_fields=["evidence", "updated_at"])
print(json.dumps({"incompatíveis": len(invalid), "pares": invalid}, ensure_ascii=False))
