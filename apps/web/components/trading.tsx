"use client";
import { useState, useEffect, useRef } from "react";
import { LiveUnitaryComparison } from "./live-unitary-comparison";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  SlidersHorizontal,
  TrendingUp,
  TrendingDown,
  Equal,
  ScanLine,
  X,
  FileSpreadsheet,
  Printer,
  Bell,
} from "lucide-react";
import {
  apiFetch,
  formatDate,
  type Account,
  type ComparisonRow as Row,
  type Retailer,
  type ProductList,
  type Product,
  type DashboardSummary,
} from "@/lib/api";
import {
  PriceTable,
  amount,
  money,
  percent,
  tone,
  stats,
  type Result,
} from "./price-table";
const titles = {
  unitary: "Comparação unitária",
  overview: "Visão geral das listas",
  comparison: "Comparação por lista",
  opportunities: "Oportunidades",
  offers: "Promoções",
  alerts: "Alertas",
  reports: "Relatórios",
  history: "Histórico de preços",
  automation: "Central de coletas",
};
export type Screen = keyof typeof titles;
type Props = {
  filter: (s: string) => void;
  user: Account;
  list: ProductList | null;
  lists: ProductList[];
  selectList: (id: number) => void;
  screen: Screen;
  navigate: (s: Screen) => void;
  rows: Row[];
  shops: Retailer[];
  loading: boolean;
  error: unknown;
  update: () => void;
  reload: () => void;
  dashboard?: DashboardSummary;
  query: string;
  initialFilter: string;
  toast: (t: string) => void;
  initialProduct:Product|null;
  onChooseProduct:(product:Product|null)=>void;
};
type Point = [
  number,
  number,
  string,
  number,
  number | null,
  string,
  number | null,
];
type Series = { points: Point[]; archives: { id: number; day: string }[] };
type Slot = { time: string; mode: string };
type Operations = {
  received: number;
  last_task: string;
  runs: {
    id: number;
    kind: string;
    status: string;
    total: number;
    waiting: number;
    failed: number;
    deferred: number;
    started_at: string;
    finished_at: string;
  }[];
  shops: {
    id: number;
    name: string;
    error: string;
    last: string;
    paused: boolean;
    failures: number;
    pending: number;
  }[];
  slots: Slot[];
  ttl: number;
  queries: {
    product__description: string;
    retailer__name: string;
    evidence__generated_search_term: string;
  }[];
};
const colors = [
  "#2563eb",
  "#059669",
  "#dc2626",
  "#d97706",
  "#8b5cf6",
  "#0891b2",
];
const day = (d: string) => d.slice(8, 10) + "/" + d.slice(5, 7);
const mean = (a: number[]) => a.reduce((x, y) => x + y, 0) / a.length;
function useSaved<T>(key: string, initial: T) {
  const [value, set] = useState<T>(() => {
    try {
      return JSON.parse(localStorage.getItem(key) || "null") ?? initial;
    } catch {
      return initial;
    }
  });
  return [
    value,
    (v: T) => {
      set(v);
      try {
        localStorage.setItem(key, JSON.stringify(v));
      } catch {}
    },
  ] as const;
}
function Trend({
  points,
  shops,
  product = false,
}: {
  points: Point[];
  shops: Retailer[];
  product?: boolean;
}) {
  const days = [...new Set(points.map((p) => p[2].slice(0, 10)))].sort();
  const groups = new Map<string, Point[]>();
  for (const p of points) {
    const k = p[2].slice(0, 10) + "-" + p[0];
    const group = groups.get(k) || [];
    group.push(p);
    groups.set(k, group);
  }
  const ref = shops.find((s) => s.is_reference)?.id;
  const buckets = new Map<string, number[]>();
  for (const [k, group] of groups) {
    const own = group.find((p) => p[1] === ref);
    if (product) {
      for (const p of group) buckets.set(k.slice(0, 10) + ":" + p[1], [+p[3]]);
      continue;
    }
    if (!own?.[5]) continue;
    const matches = group.filter((p) => p[1] !== ref && p[5] === own[5]);
    if (!matches.length) continue;
    const date = k.slice(0, 10),
      values = buckets.get(date) || [];
    values.push((+own[3] / Math.min(...matches.map((p) => +p[3]))) * 100);
    buckets.set(date, values);
  }
  const lines = (product ? shops : [{ id: 0, name: "Índice Pompeia" }])
    .map((s, i) => ({
      name: s.name,
      color: colors[i % 6],
      values: days.map((d) =>
        mean(buckets.get(product ? d + ":" + s.id : d) || []),
      ),
    }))
    .filter((l) => l.values.some(Number.isFinite));
  if (!lines.length)
    return (
      <p className="blank">Ainda não há leituras suficientes neste período.</p>
    );
  const all = lines.flatMap((l) => l.values).filter(Number.isFinite);
  const low = Math.min(...all),
    high = Math.max(...all),
    pad = (high - low) * 0.15 || 1;
  const y = (v: number) =>
    165 - ((v - low + pad) / (high - low + pad * 2)) * 145;
  const x = (i: number) =>
    days.length === 1 ? 345 : 78 + (535 * i) / (days.length - 1);
  return (
    <>
      <svg
        className="trade-chart"
        viewBox="0 0 640 200"
        role="img"
        aria-label={
          product
            ? "Último preço por dia e por loja"
            : "Índice diário em relação ao menor preço concorrente"
        }
      >
        {[0, 0.5, 1].map((f) => {
          const n = low - pad + (high - low + pad * 2) * f;
          return (
            <g key={f}>
              <line
                x1="74"
                y1={y(n)}
                x2="620"
                y2={y(n)}
                stroke="var(--line)"
                strokeDasharray="4 4"
              />
              <text x="65" textAnchor="end" y={y(n) + 4}>
                {product ? money(n) : n.toFixed(1)}
              </text>
            </g>
          );
        })}
        {days.map(
          (d, i) =>
            i % Math.ceil(days.length / 7) === 0 && (
              <text key={d} x={x(i)} textAnchor="middle" y="191">
                {day(d)}
              </text>
            ),
        )}
        {lines.map((l) => (
          <g key={l.name}>
            <path
              d={l.values
                .map((n, i) =>
                  Number.isFinite(n)
                    ? (Number.isFinite(l.values[i - 1]) ? "L" : "M") +
                      x(i) +
                      " " +
                      y(n)
                    : "",
                )
                .join(" ")}
              fill="none"
              stroke={l.color}
              strokeWidth="2.6"
              strokeLinejoin="round"
            />
            {l.values.map(
              (n, i) =>
                Number.isFinite(n) && (
                  <circle
                    key={i}
                    cx={x(i)}
                    cy={y(n)}
                    r={days.length > 45 ? 2 : 4}
                    fill={l.color}
                  >
                    <title>
                      {l.name} · {day(days[i]!)} ·{" "}
                      {product ? money(n) : n.toFixed(2)}
                    </title>
                  </circle>
                ),
            )}
          </g>
        ))}
      </svg>
      <div className="legends">
        {lines.map((l) => (
          <span key={l.name}>
            <i style={{ background: l.color }} />
            {l.name}
          </span>
        ))}
      </div>
    </>
  );
}

function HistoryPanel({
  row,
  shops,
  listId,
}: {
  row: Row;
  shops: Retailer[];
  listId: number;
}) {
  const [period, set] = useState(30);
  const query = useQuery({
    queryKey: ["series", listId, row.product.id, period],
    queryFn: () =>
      apiFetch<Series>(
        "listas/" +
          listId +
          "/historico/?product=" +
          row.product.id +
          "&days=" +
          period,
      ),
  });
  const points = query.data?.points || [];
  return (
    <div className="tile">
      <div className="trade-tools">
        <h2>{row.product.description}</h2>
        <select
          aria-label="Período"
          value={period}
          onChange={(e) => set(+e.target.value)}
        >
          {[7, 15, 30, 90, 180, 365].map((n) => (
            <option value={n} key={n}>
              {n} dias
            </option>
          ))}
        </select>
      </div>
      {query.isError ? (
        <p>Falha ao carregar o histórico.</p>
      ) : query.isLoading ? (
        <p>Carregando…</p>
      ) : (
        <>
          <p>Último preço regular de cada dia · São Paulo</p>
          <Trend points={points} shops={shops} product />
          <div className="wide">
            <table>
              <thead>
                <tr>
                  {[
                    "Mercado",
                    "Última coleta",
                    "Mínimo",
                    "Média",
                    "Máximo",
                    "Variação",
                    "Dias em oferta",
                  ].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shops.map((s) => {
                  const a = points.filter((p) => p[1] === s.id),
                    v = a.map((p) => +p[3]);
                  return v.length ? (
                    <tr key={s.id}>
                      <td>{s.name}</td>
                      <td>{formatDate(a.at(-1)?.[2])}</td>
                      <td>{money(Math.min(...v))}</td>
                      <td>{money(mean(v))}</td>
                      <td>{money(Math.max(...v))}</td>
                      <td>
                        {v.length > 1
                          ? percent((v.at(-1)! / v[0]! - 1) * 100)
                          : "—"}
                      </td>
                      <td>
                        {a.filter((p) => p[4] || p[6]).length} / {v.length}
                      </td>
                    </tr>
                  ) : null;
                })}
              </tbody>
            </table>
          </div>
          <details>
            <summary>Consultar leituras diárias</summary>
            {points
              .slice()
              .reverse()
              .map((p) => (
                <div className="lineitem" key={p[1] + p[2]}>
                  {formatDate(p[2])} · {shops.find((s) => s.id === p[1])?.name}
                  <b>
                    {money(+p[3])} / {p[5]}{" "}
                    {p[4] ? " · Oferta " + money(+p[4]) : ""}
                    {p[6] ? " · Clube " + money(+p[6]) : ""}
                  </b>
                </div>
              ))}
          </details>
        </>
      )}
    </div>
  );
}
const terminalLabels: Record<string, string> = {
  preco_atual_coletado: "Preço atual coletado",
  candidato_encontrado_aguardando_confirmacao: "Aguardando confirmação",
  mais_de_um_candidato_ambiguo: "Candidatos ambíguos",
  nenhum_resultado_nas_consultas_executadas: "Consultas sem resultado",
  candidatos_rejeitados_com_motivos: "Candidatos rejeitados",
  produto_indisponivel_com_evidencia_de_detalhe: "Produto indisponível",
  fora_de_sortimento_confirmado_por_pessoa_ou_fonte_confiavel: "Fora de sortimento confirmado",
  falha_de_rede_ou_limite_de_acesso: "Falha de rede ou acesso",
  conector_nao_verificado_ou_desabilitado: "Conector não verificado",
  fonte_de_catalogo_ausente_ou_vencida: "Catálogo ausente ou vencido",
  identidade_divergente_na_coleta: "Identidade divergente",
  rodada_parcial_ou_interrompida: "Rodada parcial",
};

function CoverageDetails({ data, shops, dashboard }: { data: Result[]; shops: Retailer[]; dashboard?: DashboardSummary }) {
  const [market, setMarket] = useState("");
  const [state, setState] = useState("");
  const [page, setPage] = useState(0);
  const cells = data.flatMap((row) => row.row.cells.map((cell) => ({
    cell, product: row.row.product,
    status: cell.terminal_state || (cell.current_price ? "preco_atual_coletado" : "rodada_parcial_ou_interrompida"),
  })));
  return <div className="tile">
    <div className="eyeline">COBERTURA · LISTA ATIVA</div>
    <h2>Cobertura da lista por mercado</h2>
    <p>Preços lidos por identidade. Estoque desconhecido é indicado à parte.</p>
    {shops.map((shop) => {
      const summary = dashboard?.markets.find((m) => m.retailer_id === shop.id);
      const count = summary?.exact ?? 0;
      const total = summary?.total ?? data.length;
      return <div className="barrow" key={shop.id}>
        <div><span>{shop.name}</span><b>{count}/{total} · {Math.round(100 * count / (total || 1))}%</b></div>
        <progress max={total || 1} value={count} />
        <small>{summary?.similar ?? 0} similares · {summary?.pending ?? 0} sem preço vigente
          {summary?.unknown_stock ? ` · ${summary.unknown_stock} sem estoque confirmado` : ""}
          {summary?.source_available === false ? " · Fonte indisponível" : ""}
          {summary?.last_observed_at ? ` · Última leitura ${formatDate(summary.last_observed_at)}` : ""}</small>
      </div>;
    })}
    <details>
      <summary>Estados e evidências por produto</summary>
      <select aria-label="Mercado" value={market} onChange={(e) => {setMarket(e.target.value); setPage(0)}}>
        <option value="">Todos os mercados</option>
        {shops.map((shop) => <option key={shop.id} value={shop.id}>{shop.name}</option>)}
      </select>
      <select aria-label="Estado" value={state} onChange={(e) => {setState(e.target.value); setPage(0)}}>
        <option value="">Todos os estados</option>
        {Object.entries(terminalLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      {cells.filter((row) => (!market || String(row.cell.retailer.id) === market) &&
        (!state || row.status === state)).slice(page * 50, (page + 1) * 50).map(({ cell, product, status }) =>
        <details key={product.id + ":" + cell.retailer.id}>
          <summary>{product.erp_code} · {product.description} · {cell.retailer.name} · {terminalLabels[status]}</summary>
          <p>{cell.terminal_reason || "Rodada ainda não registrada"}</p>
          <pre>{JSON.stringify(cell.terminal_evidence || {}, null, 2)}</pre>
        </details>)}
      <div className="trade-tools">
        <button disabled={page === 0} onClick={() => setPage(page - 1)}>Anterior</button>
        <span>Página {page + 1}</span>
        <button disabled={(page + 1) * 50 >= cells.filter((row) => (!market || String(row.cell.retailer.id) === market) && (!state || row.status === state)).length} onClick={() => setPage(page + 1)}>Próxima</button>
      </div>
    </details>
  </div>;
}

function Overview({
  data,
  shops,
  points,
  open,
  navigate,
  filter,
  dashboard,
}: {
  data: Result[];
  shops: Retailer[];
  points: Point[];
  open: (n: number) => void;
  navigate: Props["navigate"];
  filter: (s: string) => void;
  dashboard?: DashboardSummary;
}) {
  const pairs = data.filter((d) => d.best),
    loss = pairs.filter((d) => d.delta > 0).sort((a, b) => b.gap - a.gap),
    win = pairs.filter((d) => d.delta < 0),
    ties = pairs.length - loss.length - win.length;
  const recent = data
    .flatMap((d) => d.row.cells)
    .map((c) => c.current_price?.observed_at)
    .filter(Boolean)
    .sort()
    .at(-1);
  const index = mean(pairs.map((d) => 100 + d.gap));
  const cards = [
    {
      title: "Comparáveis",
      n: pairs.length,
      icon: ScanLine,
      color: "blue",
      label: "de " + data.length + " produtos",
    },
    {
      title: "Mais baratos",
      n: win.length,
      icon: TrendingDown,
      color: "win",
      label: "abaixo do menor preço",
    },
    {
      title: "Mais caros",
      n: loss.length,
      icon: TrendingUp,
      color: "loss",
      label: "acima do menor preço",
    },
    {
      title: "Empates",
      n: ties,
      icon: Equal,
      color: "neutral",
      label: "no menor preço",
    },
  ];
  const rank = shops
    .map((s) => {
      const q = data.flatMap((d) =>
        d.row.cells.filter((c) => c.retailer.id === s.id),
      );
      const priced = q.filter((c) => c.current_price);
      const found = q.filter((c) => !c.current_price && c.candidate_count > 0);
      const comp = q.filter((c) => c.difference != null);
      return {
        ...s,
        count: priced.length,
        found: found.length,
        n: comp.length,
        avg: mean(comp.map((c) => Number(c.difference_percent))),
      };
    })
    .sort(
      (a, b) =>
        Number(b.is_reference) - Number(a.is_reference) || b.count - a.count,
    );
  const cats = [
    ...new Set(pairs.map((d) => d.row.product.category || "Sem categoria")),
  ].map((name) => {
    const group = pairs.filter(
      (d) => (d.row.product.category || "Sem categoria") === name,
    );
    return { name, n: group.length, gap: mean(group.map((d) => d.gap)) };
  });
  return (
    <>
      {dashboard && <p className="blank">Painel calculado em {formatDate(dashboard.generated_at)} · atualização automática a cada 30 segundos.</p>}
      {dashboard?.collection && <div className="tile">
        <b>Rodada #{dashboard.collection.id} · {dashboard.collection.status}</b>
        <p>{dashboard.collection.processed} de {dashboard.collection.total} tarefas processadas</p>
        <progress max={dashboard.collection.total || 1} value={dashboard.collection.processed} />
      </div>}
      <div className="trade-cards">
        {cards.map((c) => (
          <button
            key={c.title}
            onClick={() =>
              filter(
                c.color === "blue"
                  ? "comparavel"
                  : c.color === "neutral"
                    ? "tie"
                    : c.color,
              )
            }
            className={"tile " + c.color}
          >
            <span>
              <c.icon size={18} />
              {c.title}
            </span>
            <b>{c.n}</b>
            <small>{c.label}</small>
          </button>
        ))}
      </div>
      <div className="trade-split">
        <div className="tile">
          <div className="eyeline">COMPETITIVIDADE · 30 DIAS</div>
          <div className="trade-tools">
            <h2>Índice Pompeia</h2>
            <b className={tone(index - 100)}>
              {Number.isFinite(index)
                ? index.toFixed(1).replace(".", ",")
                : "—"}
            </b>
          </div>
          <p>
            Base 100 = menor preço concorrente. Abaixo de 100, o Pompeia custa
            menos em média.
          </p>
          <Trend points={points} shops={shops} />
          <small>
            Última leitura {recent ? formatDate(recent) : "—"} · A cesta pode
            mudar a cada dia.
          </small>
        </div>
        <CoverageDetails data={data} shops={shops} dashboard={dashboard} />
      </div>
      <div className="tile summary-note">
        <b>Resumo da lista</b>
        <p>
          {pairs.length
            ? loss.length +
              " produtos acima do menor preço e " +
              win.length +
              " abaixo. " +
              loss.filter((d) => d.gap > 10).length +
              " estão mais de 10% acima. "
            : ""}
          {data.length - pairs.length} produtos ainda não têm par comparável.
        </p>
      </div>
      {!!dashboard?.indicative_products && <div className="tile">
        <h2>Comparações indicativas · {dashboard.indicative_products}</h2>
        <p>Preços exatos com estoque não confirmado em pelo menos uma loja. Estes valores exigem verificação de disponibilidade.</p>
        {dashboard.indicative_opportunities.map((item) => <button className="lineitem" key={item.product_id} onClick={() => open(item.product_id)}>
          <span>{item.description}<small>{item.retailer} · {money(+item.other_price)} contra {money(+item.reference_price)} no Pompeia</small></span>
          <b className={tone(+item.difference_percent)}>{percent(+item.difference_percent)}</b>
        </button>)}
      </div>}
      <div className="trade-split">
        <div className="tile">
          <div className="trade-tools">
            <h2>Maiores diferenças</h2>
            <button onClick={() => navigate("opportunities")}>
              Ver todas <ArrowRight size={14} />
            </button>
          </div>
          {loss.slice(0, 6).map((d) => (
            <button
              className="lineitem"
              key={d.row.item_id}
              onClick={() => open(d.row.product.id)}
            >
              <span>
                {d.row.product.description}
                <small>
                  {d.best!.retailer.name} · {money(amount(d.best))} contra{" "}
                  {money(d.own)} no Pompeia
                </small>
              </span>
              <b className="loss">{percent(d.gap)}</b>
            </button>
          ))}
          {!loss.length && <p>Nenhum preço acima da concorrência.</p>}
        </div>
        <div className="tile">
          <h2>Ranking dos concorrentes</h2>
          <p>Diferença média do Pompeia nos itens em comum</p>
          {rank
            .filter((s) => s.n)
            .sort((a, b) => b.avg - a.avg)
            .map((s) => (
              <div className="lineitem" key={s.id}>
                <span>
                  {s.name}
                  <small>{s.n} itens comparados</small>
                </span>
                <b className={tone(s.avg)}>{percent(s.avg)}</b>
              </div>
            ))}
          <details>
            <summary>Diferença por categoria</summary>
            {cats.map((c) => (
              <div className="lineitem" key={c.name}>
                {c.name} · {c.n}
                <b>{percent(c.gap)}</b>
              </div>
            ))}
          </details>
        </div>
      </div>
    </>
  );
}
type Offer = {
  shop: string;
  start: string;
  end: string;
  price: number;
  kind: string;
  name: string;
  source: string;
};
function LocalOffers({ shops, text }: { shops: Retailer[]; text: string }) {
  const { data, isError } = useQuery({
    queryKey: ["offers"],
    queryFn: () =>
      apiFetch<{ ready: boolean; rows: Offer[] }>("operacao/ofertas/"),
    refetchInterval: 60000,
  });
  const offers =
    data?.rows.filter(
      (o) =>
        shops.some((s) => s.slug === o.shop) &&
        fold(o.name).includes(fold(text)),
    ) || [];
  return (
    <div className="tile">
      <h2>Encartes e documentos fiscais · {offers.length}</h2>
      <p>
        {isError
          ? "Falha na leitura"
          : !data?.ready
            ? "Aguardando leitor de arquivos."
            : "Leituras indicativas, separadas da comparação de preços regulares."}
      </p>
      {offers.length > 0 && (
        <div className="wide">
          <table>
            <thead>
              <tr>
                <th>Produto</th>
                <th>Loja</th>
                <th>Valor lido</th>
                <th>Fonte</th>
                <th>Período</th>
              </tr>
            </thead>
            <tbody>
              {offers.map((o, i) => (
                <tr key={i}>
                  <td>{o.name}</td>
                  <td>{shops.find((s) => s.slug === o.shop)?.name}</td>
                  <td>{money(o.price)}</td>
                  <td>
                    {o.kind} · {o.source}
                  </td>
                  <td>
                    {day(o.start)} a {day(o.end)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
function Automation({
  op,
  admin,
  refresh,
  toast,
  update,
}: {
  op: Operations;
  admin: boolean;
  refresh: () => void;
  toast: Props["toast"];
  update: Props["update"];
}) {
  const [slots, set] = useState(op.slots);
  const [busy, setBusy] = useState(false);
  async function save(file?: File) {
    setBusy(true);
    try {
      if (file) {
        const form = new FormData();
        form.append("file", file);
        const res = await apiFetch<{ total: number; added: number }>(
          "operacao/catalogo/",
          { method: "POST", body: form },
        );
        toast(
          res.total +
            " produtos atualizados · " +
            res.added +
            " códigos adicionados",
        );
      } else {
        const res = await apiFetch<{ slots: Slot[] }>("operacao/agenda/", {
          method: "POST",
          body: JSON.stringify({ slots }),
        });
        set(res.slots);
        toast("Agenda atualizada");
      }
      refresh();
    } catch (e) {
      toast(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function probe(id: number) {
    setBusy(true);
    try {
      const result = await apiFetch<{ run: number }>(
        "operacao/testar/" + id + "/",
        { method: "POST" },
      );
      toast("Teste de coleta #" + result.run + " agendado");
      refresh();
    } catch (e) {
      toast(String(e));
    } finally {
      setBusy(false);
    }
  }
  const modes: Record<string, string> = {
    full: "Completa",
    discover: "Buscar vínculos",
    retry: "Recuperar falhas",
    prices: "Atualizar preços",
  };
  const nowMinute = new Intl.DateTimeFormat("pt-BR", {
    timeZone: "America/Sao_Paulo",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date());
  const next =
    op.slots.find((s) => s.time > nowMinute)?.time || op.slots[0]?.time;
  return (
    <>
      <div className="tile summary-note">
        <b>{op.received} leituras de preço em 24h</b>
        <p>
          Última atividade da fila {formatDate(op.last_task)} · Próximo ciclo às{" "}
          {next} · São Paulo
        </p>
      </div>
      <div className="tile">
        <div className="trade-tools">
          <h2>Execuções</h2>
          <button onClick={update}>Atualizar lista agora</button>
        </div>
        {op.runs.slice(0, 4).map((r) => (
          <div key={r.id} className="barrow">
            <div>
              <b>
                #{r.id} · {r.kind} · {r.status}
              </b>
              <span>
                {r.total - r.waiting} / {r.total}
              </span>
            </div>
            <progress max={r.total || 1} value={r.total - r.waiting} />
            <small>
              {formatDate(r.started_at)} · {r.failed} falhas · {r.deferred}{" "}
              adiadas
            </small>
          </div>
        ))}
        <details>
          <summary>Execuções anteriores</summary>
          {op.runs.slice(4).map((r) => (
            <p key={r.id}>
              #{r.id} · {formatDate(r.started_at)} · {r.status} · {r.total}{" "}
              tarefas · {r.failed} falhas
            </p>
          ))}
        </details>
      </div>
      <div className="trade-split">
        <div className="tile">
          <h2>Conectores · últimas 24h</h2>
          {op.shops.map((s) => (
            <div key={s.id} className="lineitem">
              <span>
                {s.name}
                <small>
                  {s.last ? formatDate(s.last) : "Sem leitura"} · {s.pending} na
                  fila · {s.failures} falhas
                </small>
                {s.error && <small className="loss">{s.error}</small>}
              </span>
              <div>
                <b>{s.paused ? "Pausado" : s.pending ? "Na fila" : "—"}</b>
                {admin && (
                  <button
                    className="test-market"
                    disabled={busy}
                    onClick={() => probe(s.id)}
                  >
                    Testar coleta
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
        <div className="tile">
          <h2>Agenda diária</h2>
          <p>Horário de São Paulo · validade de {op.ttl} horas</p>
          {slots.map((slot, i) => (
            <div className="trade-tools" key={i}>
              <input
                type="time"
                disabled={!admin}
                aria-label="Horário"
                value={slot.time}
                onChange={(e) =>
                  set(
                    slots.map((v, j) =>
                      j === i ? { ...v, time: e.target.value } : v,
                    ),
                  )
                }
              />
              <select
                disabled={!admin}
                aria-label="Tipo de coleta"
                value={slot.mode}
                onChange={(e) =>
                  set(
                    slots.map((v, j) =>
                      j === i ? { ...v, mode: e.target.value } : v,
                    ),
                  )
                }
              >
                {Object.entries(modes).map(([v, t]) => (
                  <option key={v} value={v}>
                    {t}
                  </option>
                ))}
              </select>
              {admin && (
                <button
                  aria-label="Remover horário"
                  onClick={() => set(slots.filter((_, j) => i !== j))}
                >
                  <X size={15} />
                </button>
              )}
            </div>
          ))}
          {admin && (
            <div className="trade-tools">
              <button
                onClick={() =>
                  set([...slots, { time: "12:00", mode: "prices" }])
                }
              >
                + Horário
              </button>
              <button disabled={busy} onClick={() => save()}>
                Salvar agenda
              </button>
            </div>
          )}
        </div>
      </div>
      {admin && (
        <div className="tile">
          <h2>Complementar cadastro por ERP</h2>
          <p>
            CSV UTF-8 separado por ponto e vírgula. Campos vazios preservam os
            valores. Use | para vários EANs ou sinônimos. Prioridade de 0 a 3.
          </p>
          <div className="trade-tools">
            <a
              download="modelo-cadastro.csv"
              href="data:text/csv;charset=utf-8,erp;ean;marca;categoria;departamento;comprador;fornecedor;prioridade;sinonimos;imagem%0A"
            >
              Baixar modelo
            </a>
            <input
              aria-label="Importar dados complementares"
              disabled={busy}
              type="file"
              accept=".csv"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void save(file);
                e.target.value = "";
              }}
            />
          </div>
        </div>
      )}
      <div className="tile">
        <h2>Termos gerados pela IA local</h2>
        {op.queries.map((q, i) => (
          <div className="lineitem" key={i}>
            {q.product__description} · {q.retailer__name}
            <b>{q.evidence__generated_search_term}</b>
          </div>
        ))}
      </div>
    </>
  );
}
const dimensions = {
  brand: "Marca",
  category: "Categoria",
  department: "Departamento",
  supplier: "Fornecedor",
  buyer: "Comprador",
};
const filters: Record<string, string> = {
  todos: "Todos",
  comparavel: "Comparáveis",
  loss: "Mais caros",
  win: "Mais baratos",
  five: "Acima de 5%",
  ten: "Acima de 10%",
  tie: "Empates",
  promo: "Promoção ou clube",
  down: "Queda hoje",
  up: "Alta hoje",
  fav: "Favoritos",
  sem_par: "Sem par válido",
  missing: "Preço ausente",
  desatualizado: "Vencidos",
  indisponivel: "Indisponíveis",
  preco_provisorio: "Provisórios",
  revisar_mapeamento: "Em busca",
  pendente_mapeamento: "Sem vínculo",
  nao_vendido: "Não vendidos",
  revisar: "Divergências",
};
const fold = (v: string) =>
  v
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();
type Filter = {
  text: string;
  mode: string;
  hidden: number[];
  fields: Record<string, string>;
};
export function Trading({
  filter,
  user,
  list,
  lists,
  selectList,
  screen,
  navigate,
  rows,
  shops,
  loading,
  error,
  query,
  initialFilter,
  toast,
  update,
  reload,
  dashboard,
  initialProduct,
  onChooseProduct,
}: Props) {
  const key = "bp:" + user.id + ":" + list?.id;
  const [favs, setFav] = useSaved<number[]>(key + ":favs", []);
  const [saved, setSaved] = useSaved<{ name: string; filter: Filter }[]>(
    key + ":filters",
    [],
  );
  const [dense, setDense] = useSaved(key + ":dense", false);
  const [threshold, setThreshold] = useSaved(key + ":limit", 5);
  const [notify, setNotify] = useSaved(key + ":browser", false);
  const [selected, select] = useState(0);
  const [dialog, setDialog] = useState(0);
  const modal = useRef<HTMLDialogElement>(null);
  const [opts, setOpts] = useState<Filter>({
    text: query,
    mode: initialFilter,
    hidden: [],
    fields: {},
  });
  const [report, setReport] = useState("geral");
  const hist = useQuery({
    queryKey: ["series", list?.id],
    queryFn: () => apiFetch<Series>("listas/" + list?.id + "/historico/"),
    enabled: !!list && !["automation", "unitary"].includes(screen),
    refetchInterval: 60000,
  });
  const ops = useQuery({
    queryKey: ["operations"],
    queryFn: () => apiFetch<Operations>("operacao/"),
    enabled: ["automation", "alerts"].includes(screen),
    refetchInterval: screen === "automation" ? 8000 : 60000,
  });
  const visible = shops.filter(
    (s) => s.is_reference || !opts.hidden.includes(s.id),
  );
  const ids = visible.map((s) => s.id);
  const all = rows.map((r) => stats(r, ids));
  const points = hist.data?.points || [];
  const moves: {
    id: number;
    shop: number;
    delta: number;
    prev: number;
    now: number;
  }[] = [];
  const previous = new Map<string, number>();
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "America/Sao_Paulo",
  }).format(new Date());
  for (const p of points) {
    const k = [p[0], p[1], p[5]].join("-"),
      last = previous.get(k);
    if (p[2].startsWith(today) && last && last !== +p[3] && ids.includes(p[1]))
      moves.push({
        id: p[0],
        shop: p[1],
        delta: +p[3] - last,
        prev: last,
        now: +p[3],
      });
    previous.set(k, +p[3]);
  }
  const data = all.filter((d) => {
    const { row, gap } = d,
      p = row.product,
      cells = row.cells.filter((c) => ids.includes(c.retailer.id));
    const promo = cells.some(
      (c) =>
        !c.retailer.is_reference &&
        (c.current_price?.promotional_price || c.current_price?.club_price),
    );
    if (
      (screen === "offers" && !promo) ||
      (screen === "opportunities" && !(gap > 0))
    )
      return false;
    if (
      !fold(
        [
          p.erp_code,
          p.description,
          p.brand,
          ...p.eans.map((e) => e.gtin14),
        ].join(" "),
      ).includes(fold(opts.text.trim()))
    )
      return false;
    if (
      Object.entries(opts.fields).some(
        ([k, v]) => v && p[k as keyof typeof dimensions] !== v,
      )
    )
      return false;
    switch (opts.mode) {
      case "todos":
        return true;
      case "comparavel":
        return !!d.best;
      case "win":
        return gap < 0;
      case "loss":
        return gap > 0;
      case "five":
        return gap > 5;
      case "ten":
        return gap > 10;
      case "tie":
        return d.delta === 0;
      case "promo":
        return promo;
      case "fav":
        return favs.includes(p.id);
      case "sem_par":
        return !d.best;
      case "missing":
        return cells.some((c) => !c.current_price);
      case "down":
      case "up":
        return moves.some(
          (m) =>
            m.id === p.id && (opts.mode === "down" ? m.delta < 0 : m.delta > 0),
        );
      default:
        return cells.some((c) => c.state === opts.mode);
    }
  });
  const flagged = all
    .filter((d) => d.gap >= threshold && d.delta > 0)
    .sort((a, b) => b.gap - a.gap);
  const signal = flagged.map((d) => d.row.item_id + "-" + d.gap).join("|");
  useEffect(() => {
    if (
      !notify ||
      !signal ||
      !("Notification" in window) ||
      Notification.permission !== "granted"
    )
      return;
    if (localStorage.getItem(key + ":signal") === signal) return;
    new Notification("Busca-Preço", {
      body: flagged.length + " produtos acima do limite configurado.",
      tag: key,
    });
    localStorage.setItem(key + ":signal", signal);
  }, [notify, signal, key, flagged.length]);
  function open(id: number) {
    setDialog(id);
    modal.current?.showModal();
  }
  const current = rows.find((r) => r.product.id === selected) || rows[0]!;
  const detail = rows.find((r) => r.product.id === dialog);
  const url =
    "/api/v1/listas/" +
    list?.id +
    "/exportar/?tipo=" +
    report +
    "&itens=" +
    data.map((d) => d.row.item_id).join(",") +
    "&formato=";
  const showFilters = [
    "comparison",
    "offers",
    "opportunities",
    "reports",
  ].includes(screen);
  return (
    <div className="trading">
      <div className="trade-header">
        <div>
          <span className="eyeline">POMPEIA / LOJA 02</span>
          <h1>{titles[screen]}</h1>
        </div>
        <div className="trade-tools">
          {screen !== "unitary" && <select
            aria-label="Lista ativa"
            value={list?.id || ""}
            onChange={(e) => selectList(+e.target.value)}
          >
            {lists.map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
              </option>
            ))}
          </select>}
          {screen === "overview" && <button onClick={reload}><Activity size={15} /> Recarregar painel</button>}
          {!["automation", "unitary"].includes(screen) && (
            <button className="solid" onClick={update}>
              <Activity size={15} /> Coletar preços
            </button>
          )}
        </div>
      </div>
      {screen === "unitary" ? (
        <LiveUnitaryComparison initialProduct={initialProduct} shops={shops}
          onChooseProduct={onChooseProduct} />
      ) : screen === "automation" ? (
        ops.data ? (
          <Automation
            op={ops.data}
            admin={user.role !== "comprador"}
            refresh={() => void ops.refetch()}
            update={update}
            toast={toast}
          />
        ) : (
          <p>
            {ops.isError ? "Erro ao carregar operação" : "Carregando operação…"}
          </p>
        )
      ) : error ? (
        <p>Falha ao consultar preços. Tente carregar a lista novamente.</p>
      ) : loading ? (
        <p className="blank">Carregando preços…</p>
      ) : !list || !rows.length ? (
        <p className="blank">
          Adicione produtos em Listas e importação para iniciar.
        </p>
      ) : (
        <>
          {hist.isError && (
            <p role="alert">Não foi possível carregar as séries históricas.</p>
          )}
          {screen === "overview" && (
            <Overview
              filter={filter}
              data={all}
              shops={shops}
              points={points}
              open={open}
              navigate={navigate}
              dashboard={dashboard}
            />
          )}
          {screen === "history" && (
            <>
              <select
                aria-label="Escolher produto"
                value={current.product.id}
                onChange={(e) => select(+e.target.value)}
              >
                {rows.map((r) => (
                  <option key={r.item_id} value={r.product.id}>
                    {r.product.erp_code} · {r.product.description}
                  </option>
                ))}
              </select>
              <HistoryPanel row={current} shops={shops} listId={list.id} />
            </>
          )}
          {screen === "alerts" && (
            <>
              <div className="tile">
                <div className="trade-tools">
                  <label>
                    Pompeia acima do concorrente em pelo menos{" "}
                    <input
                      type="number"
                      min={0}
                      max={999}
                      value={threshold}
                      onChange={(e) =>
                        setThreshold(
                          Math.max(0, Math.min(999, +e.target.value)),
                        )
                      }
                    />
                    %
                  </label>
                  <button
                    onClick={async () => {
                      if (notify) return setNotify(false);
                      if (
                        "Notification" in window &&
                        (await Notification.requestPermission()) === "granted"
                      )
                        setNotify(true);
                      else toast("Notificações indisponíveis neste navegador.");
                    }}
                  >
                    <Bell size={16} />
                    {notify ? "Desativar avisos" : "Ativar avisos no navegador"}
                  </button>
                </div>
                <small>
                  Avisos enquanto o painel comercial estiver aberto neste
                  navegador.
                </small>
              </div>
              <div className="trade-split">
                <div className="tile">
                  <h2>Variações de hoje · {moves.length}</h2>
                  <p>Última leitura contra o dia anterior disponível</p>
                  {moves.map((m) => (
                    <button
                      className="lineitem"
                      key={m.id + "-" + m.shop}
                      onClick={() => open(m.id)}
                    >
                      <span>
                        {
                          rows.find((r) => r.product.id === m.id)?.product
                            .description
                        }
                        <small>
                          {shops.find((s) => s.id === m.shop)?.name}
                        </small>
                      </span>
                      <b>
                        {money(m.prev)} → {money(m.now)}
                      </b>
                    </button>
                  ))}
                </div>
                <div className="tile">
                  <h2>Atenção comercial · {flagged.length}</h2>
                  {flagged.map((d) => (
                    <button
                      className="lineitem"
                      key={d.row.item_id}
                      onClick={() => open(d.row.product.id)}
                    >
                      {d.row.product.description}
                      <b className="loss">{percent(d.gap)}</b>
                    </button>
                  ))}
                </div>
              </div>
              <div className="tile">
                <h2>Saúde das fontes</h2>
                {ops.data?.shops.map((s) => (
                  <p key={s.id}>
                    {s.name} ·{" "}
                    {s.error ||
                      (!s.last ||
                      ops.dataUpdatedAt - Date.parse(s.last) > 86400000
                        ? "Sem coleta há 24 horas"
                        : "Última leitura " + formatDate(s.last))}
                  </p>
                ))}
              </div>
            </>
          )}
          {showFilters && (
            <>
              <div className="tile filter-box">
                <div className="trade-tools">
                  <input
                    type="search"
                    placeholder="Produto, ERP ou EAN"
                    value={opts.text}
                    onChange={(e) => setOpts({ ...opts, text: e.target.value })}
                  />
                  <select
                    aria-label="Situação comercial"
                    value={opts.mode}
                    onChange={(e) => setOpts({ ...opts, mode: e.target.value })}
                  >
                    {Object.entries(filters).map(([v, t]) => (
                      <option key={v} value={v}>
                        {t}
                      </option>
                    ))}
                  </select>
                  <button onClick={() => setDense(!dense)}>
                    {dense ? "Confortável" : "Compactar"}
                  </button>
                  <button
                    onClick={() =>
                      setOpts({
                        text: "",
                        mode: "todos",
                        hidden: [],
                        fields: {},
                      })
                    }
                  >
                    Limpar
                  </button>
                  {saved.length > 0 && (
                    <select
                      value=""
                      aria-label="Filtros salvos"
                      onChange={(e) => setOpts(saved[+e.target.value]!.filter)}
                    >
                      <option disabled value="">
                        Filtros salvos
                      </option>
                      {saved.map((s, i) => (
                        <option key={s.name} value={i}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  )}
                  <button
                    onClick={() => {
                      const name = prompt("Nome do filtro")?.trim();
                      if (name)
                        setSaved([
                          ...saved.filter((s) => s.name !== name),
                          { name, filter: opts },
                        ]);
                    }}
                  >
                    Salvar filtro
                  </button>
                </div>
                <details>
                  <summary>
                    <SlidersHorizontal size={14} /> Mercados e filtros avançados
                    · {visible.length} lojas
                  </summary>
                  <div className="trade-tools">
                    {shops
                      .filter((s) => !s.is_reference)
                      .map((s) => (
                        <label key={s.id}>
                          <input
                            type="checkbox"
                            checked={ids.includes(s.id)}
                            onChange={() =>
                              setOpts({
                                ...opts,
                                hidden: ids.includes(s.id)
                                  ? [...opts.hidden, s.id]
                                  : opts.hidden.filter((id) => id !== s.id),
                              })
                            }
                          />
                          {s.name}
                        </label>
                      ))}
                  </div>
                  <div className="trade-tools">
                    {Object.entries(dimensions).map(([k, label]) => {
                      const choices = [
                        ...new Set(
                          rows
                            .map((r) => r.product[k as keyof typeof dimensions])
                            .filter(Boolean),
                        ),
                      ].sort();
                      return (
                        <select
                          key={k}
                          aria-label={label}
                          disabled={!choices.length}
                          value={opts.fields[k] || ""}
                          onChange={(e) =>
                            setOpts({
                              ...opts,
                              fields: { ...opts.fields, [k]: e.target.value },
                            })
                          }
                        >
                          <option value="">
                            {label}
                            {choices.length ? "" : " · sem dados"}
                          </option>
                          {choices.map((v) => (
                            <option key={v}>{v}</option>
                          ))}
                        </select>
                      );
                    })}
                  </div>
                  {saved.map((s) => (
                    <button
                      key={s.name}
                      onClick={() =>
                        setSaved(saved.filter((v) => v.name !== s.name))
                      }
                    >
                      Excluir {s.name}
                    </button>
                  ))}
                </details>
              </div>
              {screen === "reports" && (
                <div className="tile">
                  <div className="trade-tools">
                    <select
                      aria-label="Tipo de relatório"
                      value={report}
                      onChange={(e) => setReport(e.target.value)}
                    >
                      <option value="geral">Preços e cobertura</option>
                      <option value="oportunidades">Pompeia mais caro</option>
                      <option value="promocoes">Ofertas e clube</option>
                      <option value="semana">Histórico · 7 dias</option>
                      <option value="historico">Histórico · 30 dias</option>
                    </select>
                    {data.length > 0 && (
                      <>
                        <a href={url + "xlsx"}>
                          <FileSpreadsheet size={15} /> Excel
                        </a>
                        <a href={url + "csv"}>CSV</a>
                        <button onClick={() => window.print()}>
                          <Printer size={15} /> Imprimir resumo / PDF
                        </button>
                      </>
                    )}
                  </div>
                  <p>
                    Arquivos com todas as lojas dos {data.length} produtos
                    filtrados. O resumo considera os concorrentes visíveis.
                  </p>
                  <details>
                    <summary>Relatórios diários · 19h</summary>
                    {hist.data?.archives.length ? (
                      hist.data.archives.map((a) => (
                        <a key={a.id} href={"/api/v1/relatorios/" + a.id + "/"}>
                          {a.day} · Excel{" "}
                        </a>
                      ))
                    ) : (
                      <p>
                        O primeiro arquivo ficará disponível após o fechamento.
                      </p>
                    )}
                  </details>
                  <div className="wide printable">
                    <h2>
                      {list.name} · Resumo de competitividade · {day(today)}
                    </h2>
                    <table>
                      <thead>
                        <tr>
                          <th>Produto</th>
                          <th>Pompeia</th>
                          <th>Concorrente</th>
                          <th>Menor preço externo</th>
                          <th>Diferença</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.map((d) => (
                          <tr key={d.row.item_id}>
                            <td>{d.row.product.description}</td>
                            <td>{money(d.own)}</td>
                            <td>{d.best?.retailer.name || "—"}</td>
                            <td>{money(amount(d.best))}</td>
                            <td>{percent(d.gap)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
              {screen === "offers" && (
                <LocalOffers shops={visible} text={opts.text} />
              )}
              {screen !== "reports" && (
                <div className="tile matrix">
                  <PriceTable
                    key={JSON.stringify(opts)}
                    data={data}
                    shops={visible}
                    favs={favs}
                    toggle={(id) =>
                      setFav(
                        favs.includes(id)
                          ? favs.filter((n) => n !== id)
                          : [...favs, id],
                      )
                    }
                    open={open}
                    compact={dense}
                  />
                </div>
              )}
            </>
          )}
          <dialog ref={modal} onClose={() => setDialog(0)}>
            <div className="trade-tools">
              <b>Histórico de preços</b>
              <button
                aria-label="Fechar histórico"
                onClick={() => modal.current?.close()}
              >
                <X size={16} />
              </button>
            </div>
            {detail && (
              <HistoryPanel row={detail} listId={list.id} shops={shops} />
            )}
          </dialog>
        </>
      )}
    </div>
  );
}
