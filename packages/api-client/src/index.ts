export type Role = "programador" | "administrador" | "comprador";
export type { components, operations, paths, webhooks } from "./schema";
export type MappingStatus =
  | "candidato"
  | "confirmado"
  | "nao_vendido"
  | "sem_correspondencia"
  | "divergente"
  | "rejeitado";

export interface ApiError {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown> | unknown[];
  };
}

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
}

export interface Product {
  id: number;
  erp_code: string;
  description: string;
  normalized_description: string;
  brand: string;
  measure_amount: string | null;
  measure_unit: string;
  units_per_pack: number;
  packaging: string;
  active: boolean;
  eans: Array<{ id: number; gtin14: string; primary: boolean }>;
  mapping_status: Record<string, MappingStatus>;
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
  status: "sucesso" | "sem_preco" | "erro" | "limitado" | "divergente";
  error_code: string;
  error_message: string;
}

export interface PriceCell {
  retailer: Retailer;
  mapping_status: MappingStatus | "pendente";
  external_id: string;
  external_sku: string;
  current_price: PriceObservation | null;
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

export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

