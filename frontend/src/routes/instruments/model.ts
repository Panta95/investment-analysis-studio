import type { CardUsageData } from "../../components/CardLifecycle";
import { formatCurrency, formatDate, formatNumber, plural } from "../../lib/format";
import { certificateMarketLabel } from "../../lib/labels";
import type { CardCheck, CardMarket, InstrumentCardSummary, InstrumentType } from "../../types/instrument";

interface TypeGroup { key: string; label: string; short: string; types: InstrumentType[] }

/** I gruppi dell'elenco, nell'ordine in cui compaiono, con l'etichetta breve del filtro. */
export const TYPE_GROUPS: TypeGroup[] = [
  { key: "funds", label: "ETF, ETC e fondi", short: "ETF e fondi", types: ["etf", "fund"] },
  { key: "stocks", label: "Azioni", short: "Azioni", types: ["stock"] },
  { key: "bonds", label: "Obbligazioni", short: "Obbligazioni", types: ["bond"] },
  { key: "certificates", label: "Certificati", short: "Certificati", types: ["certificate"] },
  { key: "indices", label: "Indici", short: "Indici", types: ["index"] },
];

export type UseFilter = "all" | "pf" | "other" | "none";

/** L'etichetta corta del tipo, nel riquadro grigio accanto al ticker. */
export function typeTag(card: Pick<InstrumentCardSummary, "instrument_type" | "name" | "quote_type">): string {
  switch (card.instrument_type) {
    case "etf": return /^etc$/i.test(String(card.quote_type ?? "")) ? "ETC" : "ETF";
    case "fund": return "Fondo";
    case "stock": return "Azione";
    case "bond": return /^btp/i.test(card.name ?? "") ? "BTP" : "Obbl.";
    case "certificate": return "Cert";
    case "index": return "Indice";
    default: return card.instrument_type;
  }
}

/** Dove si quota: il mercato per esteso; un fondo senza borsa è un fondo comune. */
export function marketLabel(card: Pick<InstrumentCardSummary, "instrument_type" | "exchange">): string {
  if (card.instrument_type === "index") return "Yahoo Finance";
  if (card.instrument_type === "certificate") return certificateMarketLabel(card.exchange);
  if (!card.exchange) return card.instrument_type === "fund" ? "Fondo comune" : "—";
  return card.exchange;
}

/** Il prezzo come si legge: in valuta, in punti per un indice, per 100 per un'obbligazione. */
export function priceText(card: Pick<InstrumentCardSummary, "instrument_type" | "currency"> & { market: CardMarket }): string {
  const { price } = card.market;
  if (price == null) return "—";
  if (card.instrument_type === "bond") return formatNumber(price, 2);
  if (card.instrument_type === "index") return `${formatNumber(price, 2)} pt`;
  return formatCurrency(price, card.currency || "EUR");
}

/** Sotto il prezzo: giorno e ora se è dell'ultima seduta, "al gg/mm" se è più vecchio. */
export function priceWhen(market: CardMarket, newest: string | null): string {
  if (!market.price_date) return "";
  const day = formatDate(market.price_date).slice(0, 5);
  if (newest && market.price_date < newest) return `al ${day}`;
  if (market.is_live && market.quoted_at) {
    const time = new Date(market.quoted_at);
    if (!Number.isNaN(time.getTime())) return `${day} ${time.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}`;
  }
  return day;
}

/** Una cosa da controllare in due o tre parole, come nella pillola. */
export function checkLabel(check: CardCheck): string {
  const day = check.date ? formatDate(check.date).slice(0, 5) : "";
  switch (check.kind) {
    case "suspect_prices": return plural(check.count ?? 1, "prezzo da verificare", "prezzi da verificare");
    case "stale_price": return `prezzo fermo al ${day}`;
    case "stale_holdings": return `composizione al ${day}`;
    case "card_review": return "scheda da verificare";
    case "no_prices": return "senza prezzi";
  }
}

interface UsageSummary {
  kind: Exclude<UseFilter, "all">;
  portfolios: { id: string; name: string; closed: boolean }[];
  /** Il resto in poche parole: "2 modelli", "benchmark", "1 analisi". */
  others: string[];
}

/** Dove la usi: i portafogli per nome, il resto contato. */
export function usageOf(card: { usage?: CardUsageData | null }): UsageSummary {
  const uses = card.usage?.uses ?? [];
  const seen = new Set<string>();
  const portfolios = uses.filter((use) => use.kind === "real" && !seen.has(use.id) && seen.add(use.id))
    .map((use) => ({ id: use.id, name: use.name, closed: Boolean(use.closed) }));
  const count = (kind: string) => new Set(uses.filter((use) => use.kind === kind).map((use) => use.id)).size;
  const models = count("model");
  const targets = count("target");
  const benchmarks = count("benchmark");
  const analyses = count("watchlist");
  const others = [
    models ? plural(models, "modello", "modelli") : "",
    targets ? plural(targets, "obiettivo", "obiettivi") : "",
    benchmarks ? (benchmarks === 1 ? "benchmark" : `benchmark di ${benchmarks}`) : "",
    analyses ? `${analyses} analisi` : "",
  ].filter(Boolean);
  return { kind: portfolios.length ? "pf" : others.length ? "other" : "none", portfolios, others };
}
