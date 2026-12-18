let csrfToken = "";

export class ApiRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiRequestError";
  }
}

export function setCsrfToken(value: string) {
  csrfToken = value;
}

export type Role = "programador" | "administrador" | "comprador";

export interface Account {
  id: number;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
}

export interface Retailer {
  id: number;
  slug: string;
  name: string;
  network: string;
  unit: string;
  active: boolean;
  verified: boolean;
  is_reference: boolean;
  order: number;
  checked_at: string | null;
}

export interface Product {
  id: number;
  erp_code: string;
  description: string;
  normalized_description: string;
  category: string;
  department: string;
  buyer: string;
  supplier: string;
  image_url: string;
  priority: number;
  aliases: string[];
  brand: string;
  measure_amount: string | null;
  measure_unit: string;
  units_per_pack: number;
  active: boolean;
  eans: Array<{ id: number; gtin14: string; primary: boolean }>;
  mapping_status: Record<string, string>;
}

export interface ProductList {
  id: number;
  name: string;
  description: string;
  item_count: number;
  archived: boolean;
  last_collection_at: string | null;
}

export interface DashboardSummary {
  generated_at: string;
  products: number;
  comparable_products: number;
  indicative_products: number;
  collection: { id: number; status: string; total: number; processed: number } | null;
  indicative_opportunities: Array<{
    product_id: number;
    description: string;
    retailer: string;
    reference_price: string;
    other_price: string;
    difference_percent: string;
  }>;
  markets: Array<{
    retailer_id: number;
    total: number;
    exact: number;
    similar: number;
    unknown_stock: number;
    pending: number;
    last_observed_at: string | null;
    source_available: boolean;
  }>;
}

export interface PriceObservation {
  id: number;
  observed_at: string;
  regular_price: string | null;
  promotional_price: string | null;
  club_price: string | null;
  quantity_offer: Array<Record<string, unknown>>;
  sale_unit: string;
  price_per_measure: string | null;
  availability: string;
  catalog_name: string;
  product_url: string;
  status: string;
}

export interface SearchPriceCandidate {
  id: number;
  name: string;
  observed_price: string | null;
  observed_at: string;
  product_url: string;
  external_id: string;
  external_sku: string;
}

export interface PriceCell {
  oferta_estoque_desconhecido?: {
    tipo: string;
    nome: string;
    preco: string;
    unidade?: string;
    url?: string;
    consultado_em: string;
  } | null;
  correlacao_auditada?: {
    tipo: string;
    nome: string;
    preco: string;
    unidade?: string;
    url?: string;
    auditoria_concluida_em?: string;
    consultado_em?: string;
  } | null;
  correlacao_llama?: {
    tipo: string;
    nome?: string;
    preco?: string | null;
    unidade?: string;
    url?: string;
    consultado_em?: string;
  } | null;
  retailer: Retailer;
  mapping_status: string;
  equivalence?: string;
  external_id: string;
  external_sku: string;
  current_price: PriceObservation | null;
  search_candidate: SearchPriceCandidate | null;
  candidate_count: number;
  terminal_state?: string | null;
  terminal_reason?: string | null;
  terminal_evidence?: Record<string, unknown>;
  state: string;
  difference: string | null;
  difference_percent: string | null;
}

export interface ComparisonRow {
  item_id: number;
  product: Product;
  state: string;
  reference: PriceCell | null;
  cells: PriceCell[];
}

export interface MappingCandidate {
  id: number;
  external_id: string;
  external_sku: string;
  external_gtin: string;
  product_url: string;
  name: string;
  brand: string;
  measure: string;
  score: string;
  reasons: string[];
  vetoes: string[];
  observed_price: string | null;
  evidence: Record<string, unknown>;
}

export interface MappingRecord {
  manual_price?: { price: string; observed_at: string; author_name: string; product_url: string } | null;
  id: number;
  equivalence?: string;
  product: Product;
  retailer: Retailer;
  status: string;
  candidates: MappingCandidate[];
  external_id: string;
  external_sku: string;
  product_url: string;
  catalog_name: string;
  evidence: Record<string, unknown>;
}

export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface CollectionRun {
  id: number;
  kind: string;
  product_list: number | null;
  status: string;
  totals: Record<string, number>;
  coverage_by_retailer: Record<string, unknown>;
  completed_jobs: number;
  total_jobs: number;
}

interface ErrorEnvelope {
  error?: { message?: string; details?: unknown };
  detail?: string;
}

export async function refreshCsrfToken(): Promise<string> {
  const response = await fetch("/api/v1/auth/csrf/", {
    credentials: "same-origin",
  });
  if (!response.ok)
    throw new Error("Não foi possível iniciar a sessão segura.");
  const data = (await response.json()) as { csrfToken: string };
  csrfToken = data.csrfToken;
  return csrfToken;
}

export async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (!new Set(["GET", "HEAD", "OPTIONS"]).has(method) && csrfToken) {
    headers.set("X-CSRFToken", csrfToken);
  }
  const response = await fetch(`/api/v1/${path.replace(/^\//, "")}`, {
    ...init,
    method,
    headers,
    credentials: "same-origin",
  });
  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as ErrorEnvelope;
    const message =
      payload.error?.message ||
      payload.detail ||
      `Falha na API (${response.status}).`;
    throw new ApiRequestError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function pageResults<T>(value: Page<T> | T[] | undefined): T[] {
  if (Array.isArray(value)) return value;
  return value?.results ?? [];
}

export function formatPrice(value: string | null | undefined): string {
  if (!value) return "—";
  return new Intl.NumberFormat("pt-BR", {
    style: "currency",
    currency: "BRL",
  }).format(Number(value));
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "Sem coleta";
  return new Intl.DateTimeFormat("pt-BR", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(value));
}
