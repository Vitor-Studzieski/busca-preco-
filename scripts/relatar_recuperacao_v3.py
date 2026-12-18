"""Consolidate source evidence, baseline and per-pair decisions."""
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path("apps/api").resolve()))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")
import django

django.setup()
from pricing.management.commands.recuperar_precos_v3 import compatible, exact_identity

root = Path("outputs/recuperacao-v3")
base = {(r["erp"], r["filial"]): r for r in json.loads((root / "base.json").read_text())}
rows = {}
for path in sorted(root.glob("busca-*.jsonl")):
    for line in path.read_text().splitlines():
        r = json.loads(line)
        rows[(r["erp"], r["filial"])] = r
ids = defaultdict(set)
for (erp, market), r in rows.items():
    if r.get("oferta"):
        ids[(market, r["oferta"]["id_externo"])].add(erp)
stats = defaultdict(Counter)
with (root / "pares.csv").open("w", newline="", encoding="utf-8-sig") as stream:
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["erp", "filial", "produto", "exato_anterior", "status_busca", "decisao",
                     "id_oferta", "produto_loja", "preco", "unidade", "estoque", "url",
                     "consultado_em", "busca_direta", "tentativas"])
    for key, r in sorted(rows.items()):
        erp, market = key
        old = base.get(key, {})
        offer = r.get("oferta", {})
        status = r["status"]
        collision = bool(offer and len(ids[(market, offer["id_externo"])]) > 1)
        invalid = bool(
            offer and not (
                exact_identity(r["produto"], offer["nome"])
                if status.startswith("exato") else compatible(r["produto"], offer["nome"])
            )
        )
        decision = "revisar_colisao" if collision else "revisar_identidade" if invalid else status
        c = stats[market]
        c["processados"] += 1
        c["exatos_anteriores"] += int(old.get("exato", False))
        c["status_" + status] += 1
        if collision:
            c["colisoes"] += 1
        if invalid:
            c["identidade_revisar"] += 1
        if not collision and not invalid:
            if status == "exato":
                c["exatos_fonte"] += 1
                if not old.get("exato"):
                    c["ganhos_exatos_propostos"] += 1
                elif old.get("id_exato") != offer.get("id_externo"):
                    c["correcoes_para_revisao"] += 1
            elif status == "similar":
                c["similares_fonte"] += 1
            elif status.endswith("estoque_desconhecido"):
                c["anunciados_estoque_desconhecido"] += 1
        writer.writerow([erp, market, r["produto"], old.get("exato", False), status, decision,
                         offer.get("id_externo", ""), offer.get("nome", ""), offer.get("preco", ""),
                         offer.get("unidade", ""), offer.get("estoque", ""), offer.get("url", ""),
                         offer.get("consultado_em", ""), r.get("busca_direta", ""),
                         json.dumps(r.get("tentativas", []), ensure_ascii=False)])
for c in stats.values():
    c["cobertura_exata_fonte_pct"] = round(c["exatos_fonte"] / 369 * 100, 1)
    c["cobertura_com_similares_pct"] = round((c["exatos_fonte"] + c["similares_fonte"]) / 369 * 100, 1)
summary = {"denominador": 369, "meta": 296, "pares": len(rows),
           "pares_esperados": 2214, "filiais": dict(stats),
           "nota": "Ofertas de fonte em simulação. Estoque desconhecido e colisões ficam separados."}
(root / "resumo.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
print(json.dumps(summary, ensure_ascii=False, indent=2))
