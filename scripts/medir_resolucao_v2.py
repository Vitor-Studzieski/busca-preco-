import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "outputs/v2"


def read(name: str) -> list[dict]:
    with (OUTPUT / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def key(row: dict) -> tuple[str, str]:
    return row["erp"], row["mercado"]


def main() -> None:
    current = read("resolucao_atual")
    all_keys = {key(r) for r in current}
    baseline = all_keys - {key(r) for r in read("sem_preco_v2")}
    previous = {key(r) for r in read("interface_antes") if r.get("preco")}
    now = {key(r) for r in current if r["preco_automatico"]}
    index = {key(r): r for r in current}
    with (OUTPUT / "ganhos_perdas.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["erp", "mercado", "descricao", "comparacao", "resultado", "causa_atual", "preco_atual"])
        for label, old in [("15h16", baseline), ("interface_antes", previous)]:
            for result, keys in [("ganho", now - old), ("perda", old - now)]:
                for k in sorted(keys):
                    row = index.get(k, {})
                    writer.writerow([*k, row.get("descricao", ""), label, result,
                                     row.get("causa", "fora_da_base"), row.get("preco_automatico", "")])
    stamp = datetime.fromtimestamp(
        (OUTPUT / "resolucao_atual.csv").stat().st_mtime, ZoneInfo("America/Sao_Paulo")
    ).strftime("%d/%m/%Y %H:%M:%S")
    lines = [
        "# Medições da resolução v2", "",
        f"Fotografia operacional em {stamp}, horário de Brasília. A fila pode continuar mudando.",
        "Fonte atual: PostgreSQL da interface. Base das 15h16 reconstruída pelos pares ausentes em sem_preco_v2.csv.",
        "Preços automáticos exigem observação vigente, disponível e identidade validada. Preços manuais são contados separadamente.",
        "Elegível desconta apenas ausência confirmada. Produção própria provável permanece visível até confirmação.", "",
        "| Mercado | Antes | Auto agora | Manual | Total | Elegível | Ganhos | Perdas | GTIN confirmado |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    markets = sorted({r["mercado"] for r in current})
    for market in [*markets, "Total"]:
        rows = [r for r in current if market == "Total" or r["mercado"] == market]
        subset = {key(r) for r in rows}
        excluded = sum(r["causa"] == "sem_equivalente_confirmado" for r in rows)
        gtin = sum(r.get("metodo") == "gtin" and r["vinculo"] == "confirmado" for r in rows)
        lines.append(f"| {market} | {len(baseline & subset)} | {len(now & subset)} | "
                     f"{sum(bool(r['preco_manual']) for r in rows)} | {len(rows)} | {len(rows)-excluded} | "
                     f"{len((now-baseline) & subset)} | {len((baseline-now) & subset)} | {gtin} |")
    lines += ["", "## Pendências por mercado", "",
              "| Mercado | Fila/reservado/retentativa | Ambíguo | Revisão | Ausência provável | Ausência confirmada | Acesso/fonte | Outros |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for market in markets:
        counts = Counter(r["causa"] for r in current if r["mercado"] == market and not r["preco_automatico"])
        queue = sum(counts.pop(k, 0) for k in ("na_fila", "reservado", "retentar"))
        ambiguous = counts.pop("ambiguo", 0)
        review = sum(counts.pop(k, 0) for k in ("revisar_candidatos", "revisar_identidade"))
        probable = counts.pop("sem_equivalente_provavel", 0)
        confirmed = counts.pop("sem_equivalente_confirmado", 0)
        access = sum(counts.pop(k, 0) for k in ("tauste_feed_missing", "access_limited", "network_paused"))
        lines.append(f"| {market} | {queue} | {ambiguous} | {review} | {probable} | {confirmed} | {access} | {sum(counts.values())} |")
    lines += ["", "## Regressões históricas", "",
              f"Na fotografia anterior da interface havia {len(previous)} preços. A base das 15h16 tinha "
              f"{len(previous-baseline)} perdas e {len(baseline-previous)} ganhos. "
              f"Dos pares perdidos, {len((previous-baseline) & now)} têm preço vigente agora.",
              "O arquivo [ganhos e perdas](../outputs/v2/ganhos_perdas.csv) identifica cada ERP. "
              "A reavaliação dos dez pares anteriores está em [perdas por par](perdas_v2.md).",
              "", "## Árbitro e validação humana", ""]
    bench = OUTPUT / "llm_benchmark.json"
    if bench.exists() and bench.stat().st_size:
        result = json.loads(bench.read_text())
        for model, values in result["resumo"].items():
            lines.append(f"- {model}: {values['acertos']}/{values['casos']} acertos, {values['erros']} erros de execução.")
    lines += ["Os erros de execução contam como não acertos. O limite de resposta foi de 20 segundos. "
              "Os dez rótulos são provisórios. A precisão automática em amostra cega e o recall top 5 em achados independentes estão sem medição até validação humana.",
              "", "## Fases", "",
              "| Fase | Implementação | Aceite medido |", "|---|---|---|",
              "| 0 | Base e estados da fila | 2.214 pares na fotografia |",
              "| 1 | Limite por host e prioridade | Rodadas 218–221 encerradas, com pendências de resolução registradas |",
              "| 2 | GTIN e cache de detalhe | Contagem por mercado acima; falso positivo sem medição humana |",
              "| 3 | Especificações e equivalências | Testes automatizados; sementes aguardam validação humana |",
              "| 4 | Política e árbitro restrito | Comparação acima; árbitro desativado em produção |",
              "| 5 | Revisão em lote e importação | Gabarito independente depende de achados humanos |",
              "| 6 | Categorias, níveis e preço manual | Filtro implementado; elegibilidade usa exclusões confirmadas |",
              "| 7 | Versões e ganhos/perdas | Dez pares históricos reavaliados; resultado por ERP no CSV |",
              "", "Rodadas encerradas podem conter buscas limitadas ou revalidações adiadas. A fila vazia não garante preço para todos os pares. "
              "O limite de paginação e a falta de fonte autorizada continuam registrados nas evidências operacionais.",
              ""]
    (ROOT / "docs/medicoes_v2.md").write_text("\n".join(lines), encoding="utf-8")
    report = [
        "# Relatório final da resolução v2", "",
        f"Fotografia de {stamp}, horário de Brasília. A meta é aproximar a cobertura de 369 produtos por mercado onde houver equivalentes verificáveis.", "",
        "| Mercado | Antes | Auto vigente | Manual | Total | Elegível | Revisão humana | Acesso/fonte | Ausência provável | Ausência confirmada | Outras pendências | Na fila |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for market in [*markets, "Total"]:
        rows = [r for r in current if market == "Total" or r["mercado"] == market]
        subset = {key(r) for r in rows}
        counts = Counter(r["causa"] for r in rows if not r["preco_automatico"])
        human = sum(counts.pop(k, 0) for k in ("ambiguo", "revisar_candidatos", "revisar_identidade"))
        access = sum(counts.pop(k, 0) for k in ("tauste_feed_missing", "access_limited", "network_paused"))
        probable = counts.pop("sem_equivalente_provavel", 0)
        confirmed = counts.pop("sem_equivalente_confirmado", 0)
        queue = sum(counts.pop(k, 0) for k in ("na_fila", "reservado", "retentar"))
        report.append(f"| {market} | {len(baseline & subset)} | {len(now & subset)} | "
                      f"{sum(bool(r['preco_manual']) for r in rows)} | {len(rows)} | {len(rows)-confirmed} | "
                      f"{human} | {access} | {probable} | {confirmed} | {sum(counts.values())} | {queue} |")
    report += [
        "", "Revisão humana reúne candidatos ambíguos ou com identidade pendente. Ausência provável inclui produção própria e exige confirmação. "
        "Outras pendências incluem coleta vencida ou revalidação adiada. O denominador elegível desconta apenas ausências confirmadas.",
        "", f"Em relação às 15h16, houve {len(now-baseline)} ganhos e {len(baseline-now)} perdas. "
        f"Em relação à fotografia posterior da interface, houve {len(now-previous)} ganhos e {len(previous-now)} perdas. "
        "A lista por ERP está em [ganhos e perdas](../outputs/v2/ganhos_perdas.csv).",
        "", "## Execução e limites", "",
        "As rodadas 218–221 terminaram. Houve buscas limitadas pela paginação e revalidações adiadas. "
        "A ausência de jobs na fila não implica que todos os pares tenham preço. "
        "Dois dos dez pares historicamente perdidos voltaram a ter preço vigente. "
        "Os demais estão detalhados em [perdas por par](perdas_v2.md).",
        "", "## Decisões pendentes", "",
        "- Revisar identidades e candidatos na tela de triagem. A confirmação humana determina o teto real de cobertura.",
        "- Obter fonte autorizada para o Tauste. A proveniência dos 57 preços legados não comprova autorização atual. "
        "A solicitação está em [Tauste](tauste.md).",
        "- Confirmar ou rejeitar ausência provável por mercado, especialmente produção própria. Nenhuma ausência foi confirmada nesta fotografia.",
        "- Preencher e validar o gabarito independente antes de medir precisão e recall. O árbitro permanece desativado.",
        "", "## Árbitro local", "",
    ]
    if bench.exists() and bench.stat().st_size:
        for model, values in result["resumo"].items():
            report.append(f"- {model} ({'Llama 3.2 1B' if model == 'llama' else 'Qwen2.5 1.5B'}): "
                          f"{values['acertos']}/{values['casos']} acertos, {values['erros']} erros de execução.")
    report += [
        "", "Os dez exemplos são provisórios. Erros e tempos excedidos contam como não acertos. "
        "O benchmark ocorreu sob carga compartilhada e não estima precisão em produção.",
        "", "Detalhes por fase e resultados de cobertura estão em [medições](medicoes_v2.md). "
        "As escolhas técnicas estão em [decisões](decisoes_v2.md).", "",
    ]
    (ROOT / "docs/relatorio_final_v2.md").write_text("\n".join(report), encoding="utf-8")


if __name__ == "__main__":
    main()
