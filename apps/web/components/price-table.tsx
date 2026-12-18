"use client";
import { useState } from "react";
import { ArrowUpDown, Star, ExternalLink, History } from "lucide-react";
import {
  type ComparisonRow as Row,
  type Retailer,
  type PriceCell,
  formatDate,
} from "@/lib/api";

export const money = (n: number) =>
  Number.isFinite(n)
    ? n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" })
    : "—";
export const percent = (n: number) =>
  Number.isFinite(n)
    ? n.toLocaleString("pt-BR", {
        maximumFractionDigits: 1,
        signDisplay: "exceptZero",
      }) + "%"
    : "—";
export const tone = (n: number) => (n > 0 ? "loss" : n < 0 ? "win" : "neutral");
export const amount = (cell?: PriceCell | null) =>
  Number(cell?.current_price?.regular_price ?? NaN);
export function stats(row: Row, visible?: number[]) {
  const prices = row.cells
    .filter(
      (c) =>
        c.difference != null && (!visible || visible.includes(c.retailer.id)),
    )
    .sort((a, b) => amount(a) - amount(b));
  const best = prices[0],
    own = row.reference?.state === "comparavel" ? amount(row.reference) : NaN,
    n = prices.length;
  return {
    row,
    own,
    best,
    prices,
    gap: best ? Number(best.difference_percent) : NaN,
    delta: best ? Number(best.difference) : NaN,
    mean: prices.reduce((s, c) => s + amount(c), 0) / n,
    median: n
      ? (amount(prices[Math.floor(n / 2)]) +
          amount(prices[Math.floor((n - 1) / 2)])) /
        2
      : NaN,
  };
}
export type Result = ReturnType<typeof stats>;
const labels: Record<string, string> = {
  equivalencia_filtrada: "Outro nível",
  nao_vendido: "Não vendido",
  aguardando_coleta: "Aguardando leitura",
  desatualizado: "Vencido",
  fonte_indisponivel: "Fonte autorizada indisponível",
  indisponivel: "Indisponível",
  revisar: "Divergência",
  revisar_mapeamento: "Em busca",
  pendente_mapeamento: "Sem vínculo",
  preco_provisorio: "Provisório",
};
function per(row: Row, cell: PriceCell) {
  const p = row.product,
    u = cell.current_price?.sale_unit;
  if (u === "kg" || u === "l") return money(amount(cell)) + "/" + u;
  if (!p.measure_amount || !["g", "ml", "un"].includes(p.measure_unit))
    return "";
  return (
    money(
      (amount(cell) * (p.measure_unit === "un" ? 1 : 1000)) /
        Number(p.measure_amount) /
        p.units_per_pack,
    ) +
    "/" +
    ({ g: "kg", ml: "L", un: "un" }[p.measure_unit] || "")
  );
}
export function PriceTable({
  data: inputData,
  shops,
  favs,
  toggle,
  open,
  compact,
}: {
  data: Result[];
  shops: Retailer[];
  favs: number[];
  toggle: (n: number) => void;
  open: (n: number) => void;
  compact: boolean;
}) {
  const [level, setLevel] = useState("exato");
  const data = inputData.map(({row}) => stats({
    ...row,
    cells: row.cells.map(c => c.equivalence && c.equivalence !== level
      ? {...c, current_price: null, difference: null, difference_percent: null, state: "equivalencia_filtrada"}
      : c)
  }));
  const [sort, setSort] = useState({ key: "gap", dir: -1 });
  const [page, setPage] = useState(0);
  const [width, setWidth] = useState(168);
  const size = 40,
    current = Math.min(page, Math.max(0, Math.ceil(data.length / size) - 1));
  const ordered = [...shops].sort(
    (a, b) => Number(b.is_reference) - Number(a.is_reference),
  );
  const val = (d: Result) =>
    sort.key === "gap"
      ? d.gap
      : amount(d.row.cells.find((c) => String(c.retailer.id) === sort.key));
  const rows = [...data].sort((a, b) =>
    sort.key === "name"
      ? sort.dir *
        a.row.product.description.localeCompare(
          b.row.product.description,
          "pt-BR",
        )
      : Number.isNaN(val(a))
        ? Number(!Number.isNaN(val(b)))
        : Number.isNaN(val(b))
          ? -1
          : sort.dir * (val(a) - val(b)),
  );
  function head(key: string, title: string) {
    return (
      <button
        onClick={() => {
          setPage(0);
          setSort({ key, dir: sort.key === key ? -sort.dir : 1 });
        }}
      >
        {title}{" "}
        {sort.key === key ? (
          sort.dir === 1 ? (
            "↑"
          ) : (
            "↓"
          )
        ) : (
          <ArrowUpDown size={12} />
        )}
      </button>
    );
  }
  if (!data.length)
    return (
      <p className="blank">
        Nenhum produto encontrado. Altere a lista ou os filtros.
      </p>
    );
  return (
    <>
      <div className="trade-tools">
        <b>{data.length} produtos</b>
        <label>Equivalência
          <select value={level} onChange={e => {setLevel(e.target.value); setPage(0)}}>
            <option value="exato">Exato</option>
            <option value="equivalente_mesma_marca_outra_embalagem">Mesma marca, outra embalagem</option>
            <option value="equivalente_categoria">Categoria</option>
          </select>
        </label>
        <label>
          Largura{" "}
          <input
            aria-label="Largura das colunas"
            type="range"
            min="152"
            max="270"
            value={width}
            onChange={(e) => setWidth(+e.target.value)}
          />
        </label>
        <span>Diferença do Pompeia em relação ao concorrente</span>
      </div>
      <div className={"grid-scroll " + (compact ? "dense" : "")}>
        <table
          className="market-grid"
          style={{ width: 250 + width * ordered.length + 210 }}
        >
          <thead>
            <tr>
              <th style={{ width: 250 }}>{head("name", "Produto")}</th>
              {ordered.map((s) => (
                <th key={s.id} style={{ width }}>
                  {head(String(s.id), s.name)}
                </th>
              ))}
              <th style={{ width: 210 }}>
                {head("gap", "Versus menor preço")}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(current * size, (current + 1) * size).map((d) => {
              const { row, best, own } = d,
                p = row.product;
              const min = Math.min(own, amount(best));
              return (
                <tr key={p.id}>
                  <td>
                    <div className="sku">
                      <button
                        aria-label={"Favoritar " + p.description}
                        aria-pressed={favs.includes(p.id)}
                        onClick={() => toggle(p.id)}
                      >
                        <Star
                          size={16}
                          fill={favs.includes(p.id) ? "#f59e0b" : "none"}
                        />
                      </button>
                      {p.image_url?.startsWith("https://") && !compact && (
                        <span
                          className="thumb"
                          style={{
                            backgroundImage:
                              "url(" + JSON.stringify(p.image_url) + ")",
                          }}
                        />
                      )}
                      <button onClick={() => open(p.id)}>
                        <strong>{p.description}</strong>
                        <small>
                          ERP {p.erp_code} · <History size={12} /> Histórico
                        </small>
                        {!compact && (
                          <small>
                            {[p.brand, p.category, p.eans[0]?.gtin14]
                              .filter(Boolean)
                              .join(" · ")}
                          </small>
                        )}
                      </button>
                    </div>
                  </td>
                  {ordered.map((s) => {
                    const c = row.cells.find((x) => x.retailer.id === s.id),
                      o = c?.current_price,
                      price = amount(c),
                      lead =
                        c?.state === "comparavel" &&
                        price === min &&
                        (s.is_reference || c?.difference != null);
                    return (
                      <td key={s.id} className={lead ? "minprice" : ""}>
                        {o && c ? (
                          <>
                            <button onClick={() => open(p.id)}>
                              <strong>{money(price)}</strong>
                              {c.equivalence && c.equivalence !== "exato" && <small>Equivalente · {c.equivalence.includes("categoria") ? "categoria" : "embalagem"}</small>}
                              {lead && (
                                <small className="win">Menor preço</small>
                              )}
                              {c.difference != null && (
                                <small className={tone(+c.difference)}>
                                  {+c.difference === 0
                                    ? "Empate"
                                    : percent(Number(c.difference_percent)) +
                                      " · " +
                                      money(+c.difference)}
                                </small>
                              )}
                              {o.promotional_price && (
                                <small className="win">
                                  Oferta {money(+o.promotional_price)}
                                </small>
                              )}
                              {o.club_price && (
                                <small>Clube {money(+o.club_price)}</small>
                              )}
                              {o.quantity_offer?.length > 0 && (
                                <small>Oferta por quantidade</small>
                              )}
                              {c.state === "revisar" && (
                                <small>Unidade incompatível</small>
                              )}
                              {c.state === "indisponivel" && (
                                <small className="status-indisponivel">
                                  Preço listado · sem estoque
                                </small>
                              )}
                              {c.state === "estoque_desconhecido" && (
                                <small>Preço anunciado · estoque desconhecido</small>
                              )}
                              {!compact && (
                                <>
                                  <small>{per(row, c)}</small>
                                  <small>{formatDate(o.observed_at)}</small>
                                </>
                              )}
                            </button>
                            {!compact &&
                              o.product_url?.startsWith("https://") && (
                                <a
                                  href={o.product_url}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  Fonte <ExternalLink size={11} />
                                </a>
                              )}
                          </>
                        ) : c?.oferta_estoque_desconhecido?.preco ? (
                          <>
                            <button onClick={() => open(p.id)}>
                              <strong>{money(Number(c.oferta_estoque_desconhecido.preco))}</strong>
                              <small>Preço anunciado · estoque desconhecido</small>
                              <small>{c.oferta_estoque_desconhecido.nome}</small>
                              <small>{formatDate(c.oferta_estoque_desconhecido.consultado_em)}</small>
                            </button>
                            {c.oferta_estoque_desconhecido.url?.startsWith("https://") && (
                              <a href={c.oferta_estoque_desconhecido.url} target="_blank" rel="noreferrer">Fonte <ExternalLink size={11} /></a>
                            )}
                          </>
                        ) : c?.correlacao_auditada?.preco ? (
                          <>
                            <button onClick={() => open(p.id)}>
                              <strong>{money(Number(c.correlacao_auditada.preco))}</strong>
                              <small>{c.correlacao_auditada.tipo === "correlato" ? "Correlato · preço conferido" : "Parecido · preço conferido"}</small>
                              <small>{c.correlacao_auditada.nome}</small>
                              <small>Auditoria {formatDate(c.correlacao_auditada.consultado_em || c.correlacao_auditada.auditoria_concluida_em || "")}</small>
                            </button>
                            {c.correlacao_auditada.url?.startsWith("https://") &&
                              <a href={c.correlacao_auditada.url} target="_blank" rel="noreferrer">Fonte <ExternalLink size={11} /></a>}
                          </>
                        ) : (
                          <span>
                            {c?.search_candidate?.observed_price &&
                            c.state === "preco_provisorio"
                              ? money(+c.search_candidate.observed_price) +
                                " · provisório"
                              : labels[c?.state || ""] || "Sem leitura"}
                          </span>
                        )}
                        {(o || c?.oferta_estoque_desconhecido) && c?.correlacao_auditada?.preco && (
                          <div>
                            <small>Alternativa · {money(Number(c.correlacao_auditada.preco))}</small>
                            <small>{c.correlacao_auditada.nome}</small>
                            {c.correlacao_auditada.url?.startsWith("https://") && (
                              <a href={c.correlacao_auditada.url} target="_blank" rel="noreferrer">Fonte da alternativa</a>
                            )}
                          </div>
                        )}
                      </td>
                    );
                  })}
                  <td>
                    {best ? (
                      <>
                        <b className={tone(d.gap)}>
                          {percent(d.gap)} · {money(d.delta)}
                        </b>
                        <small>{best.retailer.name}</small>
                        <small>
                          Média {money(d.mean)} · Mediana {money(d.median)}
                        </small>
                      </>
                    ) : (
                      "Sem par válido"
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="trade-tools">
        <button disabled={!current} onClick={() => setPage(current - 1)}>
          Anterior
        </button>
        {current + 1} de {Math.ceil(data.length / size)}
        <button
          disabled={(current + 1) * size >= data.length}
          onClick={() => setPage(current + 1)}
        >
          Próxima
        </button>
      </div>
    </>
  );
}
