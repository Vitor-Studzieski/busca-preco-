import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def reason(row: dict) -> str:
    candidates = row["candidatos"]
    if row["selecionado"]:
        return "Candidato selecionado offline para revalidação direta."
    if not candidates:
        return "Nenhum candidato no índice."
    best = candidates[0]
    if best.get("provisorio"):
        return "Detalhe provisório exige verificação."
    if best["faltantes"]:
        return "Atributos sem confirmação bilateral exigem revisão: " + ", ".join(best["faltantes"]) + "."
    if not best["completo"]:
        return "A especificação ainda não passou por todas as verificações."
    if best["score"] < 92:
        return "Similaridade abaixo do limiar de decisão."
    return "A margem ou a identidade estruturada ainda exige revisão."


rows = [
    json.loads(line)
    for line in (ROOT / "outputs/v2/perdas_reprocessadas.jsonl").read_text().splitlines()
]
with (ROOT / "outputs/v2/resolucao_atual.csv").open(encoding="utf-8", newline="") as stream:
    current = {(row["erp"], row["mercado"]): row for row in csv.DictReader(stream)}
lines = [
    "# Reavaliação dos dez pares da rodada 212", "",
    "O índice foi reprocessado e os candidatos elegíveis passaram por coleta direta quando a fonte permitiu. A coluna de preço reflete a fotografia operacional atual. Preços antigos de produtos divergentes não foram restaurados.", "",
    "| ERP | Mercado | Primeiro candidato offline | Pontuação | Preço vigente | Resultado offline |",
    "|---|---|---|---:|---:|---|",
]
for row in rows:
    candidate = row["candidatos"][0] if row["candidatos"] else {}
    price = current.get((str(row["erp"]), row["mercado"]), {}).get("preco_automatico")
    display_price = f"R$ {float(price):.2f}".replace(".", ",") if price else "—"
    lines.append(
        f"| {row['erp']} | {row['mercado']} | {candidate.get('nome', '—')} | "
        f"{candidate.get('score', 0):.1f} | {display_price} | {reason(row)} |"
    )
lines += ["", "Os candidatos e vereditos completos estão em [perdas reprocessadas](../outputs/v2/perdas_reprocessadas.jsonl).", ""]
(ROOT / "docs/perdas_v2.md").write_text("\n".join(lines), encoding="utf-8")
