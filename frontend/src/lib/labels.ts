import type { PortfolioRebalancing } from "../types/portfolio";

const INSTRUMENT_TYPE_LABELS: Record<string, string> = {
  etf: "ETF",
  fund: "Fondo attivo",
  stock: "Azione",
  bond: "Obbligazione",
  index: "Indice",
  certificate: "Certificato"
};

/** I due mercati italiani dei certificati, per esteso: 'SEDX' e 'ETLX' sono
 *  codici tecnici, e in scheda vanno letti come li chiama chi ci opera. */
const CERTIFICATE_MARKET_LABELS: Record<string, string> = {
  SEDX: "SeDeX",
  ETLX: "Cert-X"
};

export function certificateMarketLabel(market: string | null | undefined): string {
  if (!market) return "—";
  return CERTIFICATE_MARKET_LABELS[market.toUpperCase()] ?? market;
}

const BOND_ISSUER_TYPE_LABELS: Record<string, string> = {
  government: "Governativo",
  supranational: "Sovranazionale",
  corporate: "Corporate"
};

export function bondIssuerTypeLabel(issuerType: string | null | undefined): string {
  if (!issuerType) return "—";
  return BOND_ISSUER_TYPE_LABELS[issuerType] ?? issuerType;
}

/** Corso secco: il prezzo è al netto del rateo, che va sommato. Tel quel: il
 *  rateo è già dentro il prezzo, e sommarlo lo conterebbe due volte. */
const QUOTATION_MODE_LABELS: Record<string, string> = {
  clean: "Corso secco",
  dirty: "Tel quel"
};

export function quotationModeLabel(mode: string | null | undefined): string {
  if (!mode) return "—";
  return QUOTATION_MODE_LABELS[mode] ?? mode;
}

const COUPON_FREQUENCY_LABELS: Record<string, string> = {
  annual: "Annuale",
  semiannual: "Semestrale",
  quarterly: "Trimestrale"
};

export function couponFrequencyLabel(frequency: string | null | undefined): string {
  if (!frequency) return "—";
  return COUPON_FREQUENCY_LABELS[frequency] ?? frequency;
}

export function instrumentTypeLabel(instrumentType: string | null | undefined): string {
  if (!instrumentType) return "ETF";
  return INSTRUMENT_TYPE_LABELS[instrumentType] ?? instrumentType;
}

export const REBALANCING_LABELS: Record<PortfolioRebalancing, string> = {
  none: "Nessuno (buy-and-hold)",
  daily: "Giornaliero",
  monthly: "Mensile",
  quarterly: "Trimestrale",
  yearly: "Annuale"
};

export const TRANSACTION_TYPE_LABELS: Record<string, string> = {
  buy: "Acquisto",
  sell: "Vendita",
  redemption: "Rimborso",
  dividend: "Dividendo/cedola",
  split: "Split",
  transfer_in: "Trasferimento in ingresso"
};

/** Sul certificato il dividendo è un premio (o provento), non una cedola. */
export function transactionTypeLabel(type: string | null | undefined, instrumentType?: string | null): string {
  if (!type) return "—";
  if (type === "dividend" && instrumentType === "certificate") return "Premio/provento";
  return TRANSACTION_TYPE_LABELS[type] ?? type;
}

// Le categorie dei movimenti vivevano qui, e nel backend vivevano delle stringhe scritte
// a mano che dovevano combaciare con queste. Nessuno teneva allineate le due liste. Ora
// la fonte e' una sola (backend/app/services/categories.py) e si chiede alla API:
// GET /api/movement-categories, tramite listMovementCategories() in api/accounts.ts.

export function totalReturnLabel(totalReturn: boolean | null | undefined): string {
  if (totalReturn === true) return "Total return";
  if (totalReturn === false) return "Price return";
  return "TR non specificato";
}
