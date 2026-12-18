import csv
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from pricing.models import Mapping
from pricing.normalization import normalize_description

path = Path("/tmp/auditoria_fontes_completa.csv")
audited_at = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
count = skipped = 0
with path.open(encoding="utf-8", newline="") as stream:
    for row in csv.DictReader(stream):
        if row["status"] != "confere" or row["tipo_registrado"] not in ("correlato", "parecido"):
            continue
        mapping = Mapping.objects.filter(
            product__erp_code=row["erp"], retailer__slug=row["mercado"]
        ).first()
        suggestion = mapping.evidence.get("correlacao_llama", {}) if mapping else {}
        if (
            not mapping
            or suggestion.get("tipo") != row["tipo_registrado"]
            or normalize_description(suggestion.get("nome", ""))
            != normalize_description(row["produto_registrado"])
            or not suggestion.get("preco")
            or Decimal(suggestion["preco"]) != Decimal(row["preco_registrado"])
            or Decimal(row["preco_fonte"]) <= 0
        ):
            skipped += 1
            continue
        audited = {
            "tipo": row["tipo_registrado"],
            "nome": row["produto_fonte"],
            "preco": row["preco_fonte"],
            "unidade": suggestion.get("unidade", ""),
            "url": row["url"],
            "auditoria_concluida_em": audited_at,
            "origem": "auditoria_direta",
        }
        Mapping.objects.filter(pk=mapping.pk).update(
            evidence={**mapping.evidence, "correlacao_auditada": audited}
        )
        count += 1
print(f"Similares publicados {count}. Ignorados {skipped}.")
