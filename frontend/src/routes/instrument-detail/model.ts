import { ExposureItem } from "../../components/ExposureList";
import { formatDate, formatWeight } from "../../lib/format";
import { expenseRatioToPercent } from "../../lib/instrumentDisplay";
import type { HoldingSnapshot, HoldingSourceType, InstrumentCardDetail } from "../../types/instrument";
import type { CategoryId } from "../../types/organization";

/** Chi puo' scadere e sparire dai listini: obbligazioni e certificati, e gli ETF/fondi
 *  a scadenza (gli iBonds e simili, che liquidano al NAV finale e vengono delistati).
 *  Per loro servono la data di scadenza e il prezzo di rimborso: senza, dopo la
 *  liquidazione la app resterebbe appesa all'ultimo prezzo di borsa, che non e' il
 *  rimborso. Su un certificato il rimborso non e' nemmeno 100: dipende dal payoff, e
 *  finche' non lo si scrive la posizione resta non valorizzata, con avviso. */
/** Uno strumento senza ISIN, o con il rendimento fisso: i prezzi si calcolano
 *  dalla decorrenza invece di scaricarsi (una polizza a gestione separata). */
export function hasFixedYieldTerms(card: { primary_identifier_type?: string | null; fixed_yield?: number | null }): boolean {
  return card.primary_identifier_type === "name" || card.fixed_yield != null;
}

export function hasMaturity(kind: string | null | undefined): boolean {
  return (
    kind === "bond" ||
    kind === "certificate" ||
    kind === "etf" ||
    kind === "fund"
  );
}

export interface EditState {
  name: string;
  canonical_symbol: string;
  yahoo_symbol: string;
  isin: string;
  issuer: string;
  domicile: string;
  currency: string;
  exchange: string;
  quote_type: string;
  asset_class: string;
  expense_ratio: string;
  distribution_policy: string;
  total_return: "unknown" | "true" | "false";
  sector: string;
  country: string;
  maturity_date: string;
  coupon_rate: string;
  coupon_frequency: "" | "annual" | "semiannual" | "quarterly";
  issuer_type: "" | "government" | "supranational" | "corporate";
  redemption_price: string;
  issue_date: string;
  issue_price: string;
  fixed_yield: string;
  default_category: CategoryId | "";
  min_lot: string;
  underlying: string;
  certificate_type: string;
  capital_barrier_pct: string;
  nominal_value: string;
  strike: string;
  description: string;
  notes: string;
}

export interface HoldingsFormState {
  source_type: HoldingSourceType;
  provider: string;
  symbol: string;
  download_url: string;
  csv_text: string;
  file_name: string;
  limit: string;
  set_as_selected: boolean;
}

export const EMPTY_HOLDINGS_FORM: HoldingsFormState = {
  source_type: "morningstar",
  provider: "auto",
  symbol: "",
  download_url: "",
  csv_text: "",
  file_name: "",
  limit: "10000",
  set_as_selected: true,
};

type HoldingRow = HoldingSnapshot["rows"][number];

interface SnapshotAnalysis {
  companyCount: number;
  currencyCount: number;
  otherCount: number;
  companyWeight: number;
  currencyWeight: number;
  otherWeight: number;
  sectorExposure: ExposureItem[];
  countryExposure: ExposureItem[];
  regionExposure: ExposureItem[];
}

export function analyzeSnapshot(snapshot: HoldingSnapshot): SnapshotAnalysis {
  const stats: SnapshotAnalysis = {
    companyCount: 0,
    currencyCount: 0,
    otherCount: 0,
    companyWeight: 0,
    currencyWeight: 0,
    otherWeight: 0,
    sectorExposure: [],
    countryExposure: [],
    regionExposure: [],
  };

  for (const row of snapshot.rows) {
    const weight = numericWeight(row);
    const classification = classifyHolding(row);
    if (classification === "company") {
      stats.companyCount += 1;
      stats.companyWeight += weight;
    } else if (classification === "currency") {
      stats.currencyCount += 1;
      stats.currencyWeight += weight;
    } else {
      stats.otherCount += 1;
      stats.otherWeight += weight;
    }
  }

  stats.companyWeight = roundWeight(stats.companyWeight);
  stats.currencyWeight = roundWeight(stats.currencyWeight);
  stats.otherWeight = roundWeight(stats.otherWeight);
  stats.sectorExposure = snapshot.exposures?.sectors?.length
    ? snapshot.exposures.sectors.map(toAggregateExposureItem)
    : buildExposure(snapshot.rows, "sector");
  stats.countryExposure = snapshot.exposures?.countries?.length
    ? snapshot.exposures.countries.map(toAggregateExposureItem)
    : buildExposure(snapshot.rows, "country");
  stats.regionExposure =
    snapshot.exposures?.regions?.map(toAggregateExposureItem) ?? [];
  return stats;
}

function toAggregateExposureItem(item: {
  label: string;
  weight_pct: number;
}): ExposureItem {
  return { label: item.label, count: 0, weight: item.weight_pct };
}

export function snapshotExposureDescription(snapshot: HoldingSnapshot): string {
  if (!snapshot.exposures) {
    const coverage =
      snapshot.weight_sum == null
        ? "sconosciuta"
        : formatWeight(snapshot.weight_sum);
    return `Settori e paesi calcolati dalle righe holdings · copertura ${coverage}.`;
  }
  const basis =
    snapshot.exposures.basis === "equity"
      ? "componente azionaria"
      : snapshot.exposures.basis === "fixed_income"
        ? "componente obbligazionaria"
        : "portafoglio classificato";
  const asOf =
    snapshot.exposures.geography_as_of ?? snapshot.exposures.sector_as_of;
  return `Settori e geografia aggregati da Morningstar · ${basis}${asOf ? ` · dati al ${formatDate(asOf)}` : ""
    }.`;
}

function buildExposure(
  rows: HoldingRow[],
  field: "country" | "sector",
): ExposureItem[] {
  const buckets = new Map<string, ExposureItem>();
  for (const row of rows) {
    const label = normalizedLabel(row[field]);
    const current = buckets.get(label) ?? { label, count: 0, weight: 0 };
    current.count += 1;
    current.weight += numericWeight(row);
    buckets.set(label, current);
  }
  return Array.from(buckets.values())
    .map((item) => ({ ...item, weight: roundWeight(item.weight) }))
    .sort((left, right) => {
      if (right.weight !== left.weight) return right.weight - left.weight;
      return right.count - left.count;
    });
}

function classifyHolding(row: HoldingRow): "company" | "currency" | "other" {
  if (isCurrencyLike(row)) return "currency";

  const typeText =
    `${row.security_type ?? ""} ${row.asset_class ?? ""}`.toLowerCase();
  if (
    /\b(equity|stock|share|common stock|ordinary share|adr|gdr)\b/.test(
      typeText,
    )
  ) {
    return "company";
  }
  if (
    /\b(bond|fixed income|future|option|swap|fund|etf|cash|currency|derivative)\b/.test(
      typeText,
    )
  ) {
    return "other";
  }
  if (hasKnownValue(row.sector) && hasKnownValue(row.country)) {
    return "company";
  }
  return "other";
}

function isCurrencyLike(row: HoldingRow): boolean {
  const text =
    `${row.security_type ?? ""} ${row.asset_class ?? ""} ${row.symbol ?? ""} ${row.name ?? ""
      }`.toLowerCase();
  return [
    /\bcash\b/,
    /\bcurrency\b/,
    /\bfx\b/,
    /foreign exchange/,
    /money market/,
    /dividends? receivable/,
    /\breceivable\b/,
    /\bpayable\b/,
    /\bcollateral\b/,
    /\bdeposit\b/,
    /\bliquidit/,
  ].some((pattern) => pattern.test(text));
}

export function normalizedLabel(value: string | null | undefined): string {
  return hasKnownValue(value) ? String(value).trim() : "Non classificato";
}

function hasKnownValue(value: string | null | undefined): boolean {
  if (!value) return false;
  const normalized = value.trim().toLowerCase();
  return ![
    "n.d.",
    "n.d",
    "n/a",
    "na",
    "-",
    "--",
    "unknown",
    "not classified",
  ].includes(normalized);
}

function numericWeight(row: HoldingRow): number {
  const weight = row.weight_pct;
  return typeof weight === "number" && Number.isFinite(weight) ? weight : 0;
}

function roundWeight(value: number): number {
  return Math.round(value * 10000) / 10000;
}

export function cardToEdit(card: InstrumentCardDetail): EditState {
  return {
    name: card.name ?? "",
    canonical_symbol: card.canonical_symbol ?? "",
    yahoo_symbol: card.yahoo_symbol ?? "",
    isin: card.isin ?? "",
    issuer: card.issuer ?? "",
    domicile: card.domicile ?? "",
    currency: card.currency ?? "",
    exchange: card.exchange ?? "",
    quote_type: card.quote_type ?? "",
    asset_class: card.asset_class ?? "",
    expense_ratio: expenseRatioToPercent(card.expense_ratio),
    distribution_policy: card.distribution_policy ?? "",
    total_return:
      card.total_return == null
        ? "unknown"
        : card.total_return
          ? "true"
          : "false",
    sector: card.sector ?? "",
    country: card.country ?? "",
    maturity_date: card.maturity_date ?? "",
    coupon_rate: card.coupon_rate == null ? "" : String(card.coupon_rate),
    coupon_frequency: card.coupon_frequency ?? "",
    issuer_type: card.issuer_type ?? "",
    redemption_price:
      card.redemption_price == null ? "" : String(card.redemption_price),
    issue_date: card.issue_date ?? "",
    issue_price: card.issue_price == null ? "" : String(card.issue_price),
    fixed_yield: card.fixed_yield == null ? "" : String(card.fixed_yield),
    default_category: card.default_category ?? "",
    min_lot: card.min_lot == null ? "" : String(card.min_lot),
    underlying: card.underlying ?? "",
    certificate_type: card.certificate_type ?? "",
    capital_barrier_pct:
      card.capital_barrier_pct == null ? "" : String(card.capital_barrier_pct),
    nominal_value: card.nominal_value == null ? "" : String(card.nominal_value),
    strike: card.strike == null ? "" : String(card.strike),
    description: card.description ?? "",
    notes: card.notes ?? "",
  };
}

export function preferredHoldingsUrl(card: InstrumentCardDetail): string {
  const preferred = card.links.find(
    (link) =>
      link.link_type === "issuer_holdings_download" && link.is_preferred,
  );
  const fallback = card.links.find(
    (link) => link.link_type === "issuer_holdings_download",
  );
  return preferred?.url ?? fallback?.url ?? "";
}
