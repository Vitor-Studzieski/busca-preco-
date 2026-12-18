import csv
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "outputs/v2"
SOURCE = OUT / "rodada_212.csv"
HIGHS = {
    "pompeia-l02": 274,
    "lider-pompeia": 114,
    "lider-herculandia": 107,
    "confianca-marilia": 85,
    "tauste-marilia": 57,
    "atacadao-marilia": 36,
}


def read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def key(row: dict[str, str]) -> tuple[str, str]:
    return row["erp"], row["mercado"]


def main() -> None:
    before = {key(r): r for r in read(OUT / "interface_antes.csv")}
    rows = read(SOURCE)
    stamp = datetime.fromtimestamp(SOURCE.stat().st_mtime, ZoneInfo("America/Sao_Paulo"))
    sample = {key(r): r["causa_sqlite"] for r in read(OUT / "autopsia.csv")}
    if set(before) != {key(r) for r in rows} or len(rows) != 2214:
        raise ValueError("A extração não contém os mesmos pares da interface.")
    labels = read(BASE / "data/gabarito/achados_manuais.csv")
    complete = sum(
        bool(r["url_do_produto_no_site"].strip() and r["termo_que_digitei"].strip()) for r in labels
    )
    lines = [
        "Metas não atingidas",
        "",
        f"## PostgreSQL da interface em {stamp:%d/%m/%Y às %Hh%M} de Brasília",
        "",
        (
            "Cada unidade tem 369 produtos. Antes e agora contam preços automáticos "
            "vigentes e disponíveis. O máximo informado pelo comprador é uma referência "
            "histórica. A coluna de candidatos conta pares com algum nome no top 5 da "
            "rodada 212, inclusive opções vetadas. A contagem de confirmados inclui "
            "vínculos anteriores. Ganhos e perdas comparam os mesmos códigos ERP nos dois "
            "retratos."
        ),
        "",
        (
            "| Mercado | Máximo | Antes | Candidatos | Confirmados | Com preço agora | "
            "Ganhos | Perdas | Fila |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    totals = Counter()
    causes = Counter()
    with (OUT / "sem_preco_v2.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(rows[0]) + ["preco_antes", "causa_amostra_9"]
        )
        writer.writeheader()
        for market, maximum in HIGHS.items():
            g = [r for r in rows if r["mercado"] == market]
            counts = Counter()
            for r in g:
                b = before[key(r)]["preco"]
                counts["antes"] += bool(b)
                counts["candidatos"] += int(r["candidatos_top5"]) > 0
                counts["confirmados"] += r["vinculo"] == "confirmado"
                counts["preco"] += bool(r["preco"])
                counts["ganhos"] += bool(r["preco"] and not b)
                counts["perdas"] += bool(b and not r["preco"])
                pending = r["job"] in {"na_fila", "reservado", "retentar"}
                counts["fila"] += pending
                if r["erro"] == "tauste_feed_missing":
                    r.update(motivo="tauste_feed_missing", consultas="[]")
                if pending:
                    r.update(motivo="paginas_pendentes")
                if key(r) in sample:
                    causes[r["motivo"].split()[0]] += 1
                if not r["preco"]:
                    if r["motivo"].startswith("identidade_divergente"):
                        r["proximo_passo"] = (
                            "Comparar marca, variante, medida e detalhe antes de revalidar"
                        )
                    if not r["job"]:
                        r["estado"] = "fora_da_rodada_212"
                    elif r["job"] == "concluido":
                        r["estado"] = "processado"
                    elif r["job"] == "adiado":
                        r["estado"] = "adiado"
                    writer.writerow(dict(r, preco_antes=b, causa_amostra_9=sample.get(key(r), "")))
            totals.update(counts)
            lines.append(
                f"| {market} | {maximum} | " + " | ".join(map(str, counts.values())) + " |"
            )
    lines += [
        "| Total | "
        + str(sum(HIGHS.values()))
        + " | "
        + " | ".join(map(str, totals.values()))
        + " |",
        "",
        (
            "A rodada 212 abrange os 1.543 pares inicialmente sem vínculo confirmado. Os "
            "671 anteriores também aparecem na tabela. O agendamento das 15h reavaliou "
            "vínculos em paralelo. A versão do comparador mudou durante a execução. Esta "
            "fotografia operacional não isola o efeito de uma regra."
        ),
        "",
        "## Autópsia nos mesmos 180 pares",
        "",
        "| Causa | Rodada 9 no SQLite | Situação atual no PostgreSQL |",
        "|---|---:|---:|",
    ]
    previous = Counter(sample.values())
    for reason in sorted(set(previous) | set(causes)):
        lines.append(f"| {reason} | {previous[reason]} | {causes[reason]} |")
    lines += [
        "",
        (
            "Os bancos têm históricos diferentes. Pendências não equivalem a buscas sem "
            "resultado. A [lista de produtos sem preço](../outputs/v2/sem_preco_v2.csv) "
            "inclui as consultas registradas, candidatos, motivo e próxima ação. Lista "
            "vazia de termos também ocorre na leitura do sitemap do Confiança. O [histórico "
            "de perdas](../outputs/v2/perdas_atuais.csv) inclui observações anteriores à "
            "linha de base. O máximo histórico do Atacadão veio sem os códigos ERP, o que "
            "impede identificar com certeza quais dois itens explicam a diferença inicial."
        ),
        "",
        "## Validação independente",
        "",
        (
            f"Recall top 5 sem medição em cada uma das seis unidades, com {complete} pares "
            "completos no [gabarito](../data/gabarito/achados_manuais.csv). Faltam URL e "
            "termo de 20 a 30 achados por unidade. Precisão automática sem medição, com "
            "zero casos independentes revisados. A revisão precisa incluir positivos e "
            "negativos. A amostra cega de 30 pendências por mercado aguarda o fechamento da "
            "fila e a conferência humana. O limite de 10% permanece sem medição."
        ),
        "",
        "## Evidências e acesso",
        "",
        (
            "O Tauste respondeu HTTP 405 ao robots.txt dos dois hosts. A pausa registrada "
            "vai até 18h53 de Brasília em 17/12. Acesso público depende de permissão e nova "
            "verificação. Sem feed autorizado, a alternativa é registrar manualmente preço, "
            "autor, URL e data. O Confiança proíbe /search, /*/search e /*Nrpp=. A coleta "
            "utiliza o sitemap e detalhes de Marília."
        ),
        "",
        (
            "Veja [autópsia e hipóteses](autopsia.md), [experimentos](experimentos.md), "
            "[reavaliação dos 484 casos](../outputs/v2/reavaliacao.csv), [marcas nos "
            "detalhes](../tests/fixtures/v2/marcas/dados.csv) e [rodada em "
            "andamento](../outputs/v2/rodada_212.csv)."
        ),
    ]
    (BASE / "docs/relatorio-v2.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
