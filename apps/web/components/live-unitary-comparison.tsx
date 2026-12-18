"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import Image from "next/image";
import { ArrowRight, BarChart3, Barcode, Check, Globe2, Search, ShoppingBasket, Store } from "lucide-react";
import { formatDate, formatPrice, type Product, type Retailer } from "@/lib/api";

type Candidate = {
  external_id: string;
  name: string;
  brand: string;
  measure: string;
  product_url: string;
  observed_price: string | null;
  evidence?: { source?: string; observed_at?: string; availability?: string };
};
type MarketResult = {
  retailer: Retailer;
  state: string;
  message?: string;
  searched_term?: string;
  candidates: Candidate[];
};

const marketLogos: Record<string, { image: string; website: string }> = {
  pompeia: { image: "pompeia.png", website: "https://onlinesim.com.br/pompeia/" },
  "lider-pompeia": { image: "lider-pompeia.png", website: "https://www.smlider.com.br/1" },
  "lider-herculandia": { image: "lider-herculandia.png", website: "https://www.smlider.com.br/2" },
  tauste: { image: "tauste.svg", website: "https://www.tauste.com.br/marilia" },
  confianca: { image: "confianca.svg", website: "https://www.confianca.com.br/marilia" },
  atacadao: { image: "atacadao.png", website: "https://www.atacadao.com.br/loja/marilia" },
};

function marketBrand(slug: string) {
  return marketLogos[slug] ??
    Object.entries(marketLogos).find(([key]) => slug.startsWith(`${key}-`))?.[1];
}

function ProductPrice({ candidate }: { candidate: Candidate }) {
  const fromFeed = candidate.evidence?.source === "tauste-marilia-feed";
  const fromHome = candidate.evidence?.source === "tauste-marilia-home";
  return (
    <div>
      <p><b>{candidate.name}</b></p>
      {(candidate.brand || candidate.measure) &&
        <small>{[candidate.brand, candidate.measure].filter(Boolean).join(" · ")}</small>}
      {candidate.observed_price
        ? <p><strong className="unit-regular">{formatPrice(candidate.observed_price)}</strong><br />
          <small>{fromFeed ? "Catálogo autorizado" : fromHome ? "Página inicial do Tauste" : "Preço no site"}</small>
          {(fromFeed || fromHome) && candidate.evidence?.observed_at && <><br /><small>Consultado em {formatDate(candidate.evidence.observed_at)}</small></>}
          {candidate.evidence?.availability === "indisponivel" && <><br /><small>Sem estoque</small></>}
        </p>
        : <p className="unit-price-empty">O site não informou preço na busca.</p>}
      {candidate.product_url.startsWith("https://") &&
        <a href={candidate.product_url} target="_blank" rel="noreferrer">Ver no site</a>}
    </div>
  );
}

export function LiveUnitaryComparison({ initialProduct, shops, onChooseProduct }: {
  initialProduct: Product | null;
  shops: Retailer[];
  onChooseProduct: (product: Product | null) => void;
}) {
  const [term, setTerm] = useState(initialProduct?.description ?? "");
  const [allSizes, setAllSizes] = useState(false);
  const sequence = useRef(0);
  const [request, setRequest] = useState<{ term: string; id: number } | null>(
    initialProduct ? { term: initialProduct.description, id: 0 } : null,
  );
  const [results, setResults] = useState<{
    id: number; markets: Record<number, MarketResult>; done: boolean; error: string;
  }>({ id: -1, markets: {}, done: false, error: "" });

  useEffect(() => {
    const value = term.trim();
    if (value.length < 3 || value === request?.term) return;
    const timer = window.setTimeout(() => {
      setRequest({ term: value, id: ++sequence.current });
    }, 1200);
    return () => window.clearTimeout(timer);
  }, [term, request?.term]);

  useEffect(() => {
    if (!request) return;
    const stream = new EventSource(`/api/v1/busca/ao-vivo/?q=${encodeURIComponent(request.term)}&todos_tamanhos=${allSizes ? "1" : "0"}`);
    const id = request.id;
    stream.addEventListener("market", (event: MessageEvent<string>) => {
      const market = JSON.parse(event.data) as MarketResult;
      setResults(previous => ({
        id,
        markets: { ...(previous.id === id ? previous.markets : {}), [market.retailer.id]: market },
        done: false,
        error: "",
      }));
    });
    stream.addEventListener("done", () => {
      stream.close();
      setResults(previous => ({
        id, markets: previous.id === id ? previous.markets : {}, done: true, error: "",
      }));
    });
    stream.onerror = () => {
      stream.close();
      setResults(previous => ({
        id, markets: previous.id === id ? previous.markets : {}, done: true,
        error: "Não foi possível concluir a consulta aos mercados. Tente novamente.",
      }));
    };
    return () => stream.close();
  }, [request, allSizes]);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = term.trim();
    if (value) setRequest({ term: value, id: ++sequence.current });
  }

  function searchExample(value: string) {
    setTerm(value);
    setRequest({ term: value, id: ++sequence.current });
  }

  const current = request && results.id === request.id ? results : null;
  const markets = Object.values(current?.markets ?? {}).sort((a, b) => a.retailer.order - b.retailer.order);

  return (
    <section className="unitary-workspace live-comparison">
      <form className="unitary-search" onSubmit={search}>
        <div className="unit-search-content">
          <span className="unit-live-badge"><span /> Consulta ao vivo</span>
          <label htmlFor="unit-search">Encontre o melhor preço</label>
          <p>Busque um produto e compare os preços nos sites dos mercados.</p>
          <div className="unit-search-controls">
            <div className="unit-search-input">
              <Search size={21} aria-hidden="true" />
              <input id="unit-search" value={term} autoFocus={!initialProduct} maxLength={200}
                placeholder="Nome do produto ou código de barras" onChange={event => {
                  setTerm(event.target.value);
                  if (event.target.value.trim().length < 3) setRequest(null);
                }} />
            </div>
            <button className="unit-search-submit" type="submit" disabled={!term.trim()}>
              <Search size={17} aria-hidden="true" /> Comparar preços <ArrowRight size={17} aria-hidden="true" />
            </button>
          </div>
          <small><Globe2 size={15} aria-hidden="true" /> Busca direta nos sites dos mercados</small>
          <label className="unit-size-toggle">
            <input type="checkbox" checked={allSizes} onChange={event => {
              setAllSizes(event.target.checked);
              if (request) setRequest({ term: request.term, id: ++sequence.current });
            }} />
            Mostrar todos os tamanhos disponíveis
          </label>
        </div>
        <div className="unit-search-art" aria-hidden="true">
          <div className="unit-art-card">
            <div className="unit-art-heading"><BarChart3 size={19} /> Comparação de preços</div>
            <div className="unit-art-bar"><span style={{ width: "83%" }} /></div>
            <div className="unit-art-bar"><span style={{ width: "61%" }} /></div>
            <div className="unit-art-bar best"><span style={{ width: "42%" }} /><Check size={15} /></div>
          </div>
        </div>
      </form>
      {request && <div className="unit-summary">
        <span>Resultados nos mercados para “{request.term}”</span>
        {initialProduct && <button onClick={() => onChooseProduct(null)}>Limpar produto inicial</button>}
      </div>}
      {request && !current?.done && <p role="status" className="blank">Consultando os sites dos mercados…</p>}
      {current?.error && <p className="unit-error">{current.error}</p>}
      {request && current?.done && !markets.length && !current.error &&
        <p className="blank">{shops.length ? "Nenhum mercado respondeu à consulta." : "Nenhum mercado ativo cadastrado."}</p>}
      <div className="unit-market-grid">
        {markets.map(market => {
          const brand = marketBrand(market.retailer.slug);
          const source = (market.retailer as Retailer & { base_url?: string }).base_url || brand?.website;
          return (
          <article className="unit-market" key={market.retailer.id}>
            <header className="live-market-header">
              <div className={`live-market-logo ${market.retailer.slug.includes("tauste") ? "tauste-logo" : ""}`}>
                {brand ? <Image src={`/markets/${brand.image}`} width={62} height={44} unoptimized alt="" /> : <span>{market.retailer.name.slice(0, 2)}</span>}
              </div>
              <div><b>{market.retailer.name}</b><small>{market.retailer.unit}</small></div>
            </header>
            {market.searched_term && market.searched_term !== request?.term &&
              <small>Busca ampliada no site: {market.searched_term}</small>}
            {!market.candidates.length && <p className="unit-price-empty">
              {market.message || (market.state === "nao_encontrado"
                ? "O site não retornou produtos para esta busca." : "Consulta ao site indisponível.")}
            </p>}
            {market.candidates[0] && <ProductPrice candidate={market.candidates[0]} />}
            {market.candidates.length > 1 && (allSizes ? <div className="unit-variants">
              <small>Outras opções encontradas</small>
              {market.candidates.slice(1).map(candidate => (
                <ProductPrice key={candidate.external_id} candidate={candidate} />
              ))}
            </div> : <details>
              <summary>Outras opções ({market.candidates.length - 1})</summary>
              {market.candidates.slice(1).map(candidate => (
                <ProductPrice key={candidate.external_id} candidate={candidate} />
              ))}
            </details>)}
            {source?.startsWith("https://") && <footer className="live-market-source">
              <a href={source} target="_blank" rel="noreferrer">Site do mercado ↗</a>
            </footer>}
          </article>
        );})}
      </div>
      {!request && <div className="unit-start">
        <div className="unit-start-heading"><div>
          <span className="unit-section-kicker">PONTO DE PARTIDA</span>
          <h2>Como funciona</h2>
        </div></div>
        <div className="unit-start-steps">
          <article><span className="unit-step-icon"><ShoppingBasket size={22} /></span>
            <div><h3>1. Escolha o produto</h3><p>Digite o nome, a marca ou o código de barras.</p></div></article>
          <article><span className="unit-step-icon"><Store size={22} /></span>
            <div><h3>2. Consulte os mercados</h3><p>Os sites são consultados em tempo real.</p></div></article>
          <article><span className="unit-step-icon"><BarChart3 size={22} /></span>
            <div><h3>3. Compare os preços</h3><p>Veja os valores e as embalagens disponíveis.</p></div></article>
        </div>
        <div className="unit-examples">
          <span><Barcode size={17} aria-hidden="true" /> Experimente buscar</span>
          {["Coca-Cola 2 litros", "Arroz 5 kg", "Café 500 g"].map(example =>
            <button key={example} type="button" onClick={() => searchExample(example)}>{example} <ArrowRight size={14} /></button>
          )}
        </div>
      </div>}
    </section>
  );
}
