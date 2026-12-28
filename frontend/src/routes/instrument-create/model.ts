import { ApiError } from "../../api/http";
import { emptyToNull, numberOrDefault } from "../../lib/format";
import { parseInstrumentCardConflict } from "../../lib/instrumentCardConflict";
import { expenseRatioToPercent, percentToExpenseRatio } from "../../lib/instrumentDisplay";
import type {
  HoldingsDownloadPolicy,
  InstrumentCardConflictDetail,
  InstrumentCardCreatePayload,
  InstrumentCardDraft,
  InstrumentLinkInput
} from "../../types/instrument";
import type { SearchResult } from "../../types/market";

export interface CardFormState {
  holdings_download_policy: HoldingsDownloadPolicy;
  primary_identifier: string;
  primary_identifier_type: InstrumentCardCreatePayload["primary_identifier_type"];
  canonical_symbol: string;
  isin: string;
  morningstar_security_id: string;
  morningstar_performance_id: string;
  morningstar_fund_id: string;
  morningstar_master_portfolio_id: string;
  morningstar_universe: string;
  name: string;
  issuer: string;
  domicile: string;
  currency: string;
  exchange: string;
  quote_type: string;
  asset_class: string;
  expense_ratio: string;
  distribution_policy: string;
  provider_source: string;
  morningstar_item_range: string;
  description: string;
  notes: string;
  issuer_url: string;
  issuer_holdings_url: string;
  raw_sources: Record<string, unknown>;
}

export const EMPTY_FORM: CardFormState = {
  holdings_download_policy: "enabled",
  primary_identifier: "",
  primary_identifier_type: "unknown",
  canonical_symbol: "",
  isin: "",
  morningstar_security_id: "",
  morningstar_performance_id: "",
  morningstar_fund_id: "",
  morningstar_master_portfolio_id: "",
  morningstar_universe: "",
  name: "",
  issuer: "",
  domicile: "",
  currency: "",
  exchange: "",
  quote_type: "",
  asset_class: "",
  expense_ratio: "",
  distribution_policy: "",
  provider_source: "",
  morningstar_item_range: "0",
  description: "",
  notes: "",
  issuer_url: "",
  issuer_holdings_url: "",
  raw_sources: {}
};

export interface IndexFormState {
  symbol: string;
  name: string;
  currency: string;
  exchange: string;
  total_return: "unknown" | "true" | "false";
  description: string;
}

export const EMPTY_INDEX_FORM: IndexFormState = {
  symbol: "",
  name: "",
  currency: "",
  exchange: "",
  total_return: "unknown",
  description: ""
};

export interface StockFormState {
  symbol: string;
  name: string;
  isin: string;
  currency: string;
  exchange: string;
  sector: string;
  country: string;
  description: string;
}

export const EMPTY_STOCK_FORM: StockFormState = {
  symbol: "",
  name: "",
  isin: "",
  currency: "",
  exchange: "",
  sector: "",
  country: "",
  description: ""
};

export interface BondFormState {
  isin: string;
  name: string;
  currency: string;
  yahoo_symbol: string;
  maturity_date: string;
  coupon_rate: string;
  /** "" = lascia decidere alla scheda di Borsa Italiana. Un valore preimpostato
   *  qui sarebbe un dato "gia' scritto", e la fonte riempie solo i vuoti: un BTP
   *  semestrale nascerebbe annuale senza che nulla lo segnali. */
  coupon_frequency: "" | "annual" | "semiannual" | "quarterly";
  issuer_type: "" | "government" | "supranational" | "corporate";
  redemption_price: string;
  issue_date: string;
  issue_price: string;
  issuer: string;
  country: string;
  description: string;
}

export const EMPTY_BOND_FORM: BondFormState = {
  isin: "",
  name: "",
  currency: "",
  yahoo_symbol: "",
  maturity_date: "",
  coupon_rate: "",
  coupon_frequency: "",
  issuer_type: "",
  redemption_price: "",
  issue_date: "",
  issue_price: "",
  issuer: "",
  country: "",
  description: ""
};

/** I campi che si possono scrivere a mano su un certificato prima di crearlo.
 *  Sono pochi di proposito: sottostante, barriera, nominale e date le porta
 *  l'anagrafica di Borsa Italiana, e sovrascriverle a mano qui vorrebbe dire
 *  impedire alla fonte di compilarle -- riempie solo i vuoti. Restano quelli
 *  che servono quando la fonte non risponde o il titolo non è ancora quotato. */
export interface CertificateFormState {
  isin: string;
  name: string;
  currency: string;
  maturity_date: string;
  issuer: string;
  description: string;
}

export const EMPTY_CERTIFICATE_FORM: CertificateFormState = {
  isin: "",
  name: "",
  currency: "",
  maturity_date: "",
  issuer: "",
  description: ""
};

export type CreateMode = "isin" | "stock" | "bond" | "certificate" | "index" | "unlisted";

/** Uno strumento senza ISIN: una polizza, un fondo non quotato. */
export interface UnlistedFormState {
  name: string;
  issuer: string;
  currency: string;
  issue_date: string;
  issue_price: string;
  fixed_yield: string;
  maturity_date: string;
  description: string;
  notes: string;
}

export const EMPTY_UNLISTED_FORM: UnlistedFormState = {
  name: "",
  issuer: "",
  currency: "EUR",
  issue_date: "",
  issue_price: "1",
  fixed_yield: "",
  maturity_date: "",
  description: "",
  notes: ""
};

// Forma di un ISIN (2 lettere paese + 9 alfanumerici + 1 cifra di controllo):
// basta per capire se la query di ricerca era un ISIN da ereditare nel form.
export function isIsinLike(value: string): boolean {
  return /^[A-Za-z]{2}[A-Za-z0-9]{9}[0-9]$/.test(value.trim());
}

export function indexRank(result: SearchResult): number {
  const quoteType = (result.quote_type ?? "").toUpperCase();
  if (quoteType === "INDEX") return 2;
  if (result.symbol.startsWith("^")) return 1;
  return 0;
}

export function stockRank(result: SearchResult): number {
  const quoteType = (result.quote_type ?? "").toUpperCase();
  if (quoteType === "EQUITY" || quoteType === "STOCK") return 2;
  if (!result.symbol.startsWith("^")) return 1;
  return 0;
}

export function guessTotalReturn(name: string): IndexFormState["total_return"] | null {
  const text = name.toLowerCase();
  if (/\b(total return|net return|gross return|tr|ntr|gtr)\b/.test(text)) return "true";
  if (/\b(price return|price index|pr|pi)\b/.test(text)) return "false";
  return null;
}

/** I campi che l'utente scrive a mano: gli stessi in creazione e in modifica. */
export function formToManualFields(form: CardFormState) {
  return {
    canonical_symbol: emptyToNull(form.canonical_symbol),
    isin: emptyToNull(form.isin),
    morningstar_security_id: emptyToNull(form.morningstar_security_id),
    morningstar_performance_id: emptyToNull(form.morningstar_performance_id),
    morningstar_fund_id: emptyToNull(form.morningstar_fund_id),
    morningstar_master_portfolio_id: emptyToNull(form.morningstar_master_portfolio_id),
    morningstar_universe: emptyToNull(form.morningstar_universe),
    name: emptyToNull(form.name),
    issuer: emptyToNull(form.issuer),
    domicile: emptyToNull(form.domicile),
    currency: emptyToNull(form.currency),
    exchange: emptyToNull(form.exchange),
    quote_type: emptyToNull(form.quote_type),
    asset_class: emptyToNull(form.asset_class),
    expense_ratio: percentToExpenseRatio(form.expense_ratio),
    distribution_policy: emptyToNull(form.distribution_policy),
    description: emptyToNull(form.description),
    morningstar_item_range: numberOrDefault(form.morningstar_item_range, 0),
    notes: emptyToNull(form.notes)
  };
}

export function draftToForm(draft: InstrumentCardDraft, current: CardFormState): Partial<CardFormState> {
  return {
    primary_identifier: draft.primary_identifier,
    primary_identifier_type: draft.primary_identifier_type,
    canonical_symbol: draft.canonical_symbol ?? "",
    isin: draft.isin ?? "",
    morningstar_security_id: draft.morningstar_security_id ?? "",
    morningstar_performance_id: draft.morningstar_performance_id ?? "",
    morningstar_fund_id: draft.morningstar_fund_id ?? "",
    morningstar_master_portfolio_id: draft.morningstar_master_portfolio_id ?? "",
    morningstar_universe: draft.morningstar_universe ?? "",
    name: draft.name ?? "",
    issuer: draft.issuer ?? "",
    domicile: draft.domicile ?? "",
    currency: draft.currency ?? "",
    exchange: draft.exchange ?? "",
    quote_type: draft.quote_type ?? "",
    asset_class: draft.asset_class ?? "",
    expense_ratio: expenseRatioToPercent(draft.expense_ratio),
    distribution_policy: draft.distribution_policy ?? "",
    issuer_url: draft.issuer_url ?? current.issuer_url,
    description: draft.description ?? current.description,
    provider_source: draft.provider_source ?? current.provider_source,
    morningstar_item_range: String(draft.morningstar_item_range ?? 0),
    notes: draft.notes ?? current.notes,
    raw_sources: draft.raw_sources ?? current.raw_sources
  };
}

export function formToCreatePayload(form: CardFormState, fallbackIdentifier = ""): InstrumentCardCreatePayload {
  const links: InstrumentLinkInput[] = [];
  if (form.issuer_url.trim()) {
    links.push({
      link_type: "issuer_page",
      label: "Pagina gestore",
      url: form.issuer_url.trim(),
      format: "html",
      issuer: emptyToNull(form.issuer),
      is_preferred: true
    });
  }
  if (form.issuer_holdings_url.trim()) {
    links.push({
      link_type: "issuer_holdings_download",
      label: "Holdings gestore",
      url: form.issuer_holdings_url.trim(),
      format: inferLinkFormat(form.issuer_holdings_url),
      issuer: emptyToNull(form.issuer),
      is_preferred: true
    });
  }

  return {
    holdings_download_policy: form.holdings_download_policy,
    primary_identifier:
      form.primary_identifier || form.isin || fallbackIdentifier.trim() || form.canonical_symbol || form.name,
    primary_identifier_type: form.primary_identifier_type,
    ...formToManualFields(form),
    provider_source: emptyToNull(form.provider_source),
    raw_sources: selectedSource(form),
    links
  };
}

function selectedSource(form: CardFormState): Record<string, unknown> {
  return form.provider_source
    ? { ...form.raw_sources, selected_provider: form.provider_source }
    : form.raw_sources;
}

function inferLinkFormat(url: string): InstrumentLinkInput["format"] {
  const lower = url.toLowerCase();
  if (lower.includes(".csv")) return "csv";
  if (lower.includes(".xlsx") || lower.includes(".xls")) return "xlsx";
  if (lower.includes(".json")) return "json";
  if (lower.includes(".pdf")) return "pdf";
  return "unknown";
}

export function instrumentCardConflict(error: unknown): InstrumentCardConflictDetail | null {
  return error instanceof ApiError
    ? parseInstrumentCardConflict(error.status, error.detail)
    : null;
}

export function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}
