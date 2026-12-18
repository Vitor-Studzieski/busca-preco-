import csv
import random
from pathlib import Path

from relatorio_v2 import BASE, HIGHS, SOURCE, key, read


def select_pairs(rows: list[dict[str, str]], excluded: set[tuple[str, str]]) -> list[list[str]]:
    if any(
        r["job"] in {"na_fila", "reservado", "retentar", "falhou"}
        or r["motivo"] in {"pagina_repetida", "paginas_pendentes"}
        for r in rows
    ):
        raise ValueError("Rodada com consultas pendentes ou falha de execução.")
    rng = random.Random(212913)
    sample = []
    for market in HIGHS:
        eligible = sorted(
            (
                r
                for r in rows
                if r["mercado"] == market and not r["preco"] and key(r) not in excluded
            ),
            key=key,
        )
        if len(eligible) < 30:
            raise ValueError(f"Amostra insuficiente em {market}.")
        sample.extend(
            [[r["erp"], market, r["descricao"], "", "", ""] for r in rng.sample(eligible, 30)]
        )
    return sample


def main() -> None:
    folder: Path = BASE / "data/gabarito"
    prior = read(folder / "achados_manuais.csv")
    excluded = {(r["codigo_erp"], r["mercado"]) for r in prior}
    sample = select_pairs(read(SOURCE), excluded)
    with (folder / "amostra_cega_212.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["codigo_erp", "mercado", "descricao", "encontrei", "url", "termo"])
        writer.writerows(sample)


if __name__ == "__main__":
    main()
