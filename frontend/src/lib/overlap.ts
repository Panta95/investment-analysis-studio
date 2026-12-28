import type { ComparedEtf, ComparedHolding } from "../types/market";

/* ---- Le zone del diagramma di Venn ------------------------------------------------
   Il confronto porta tutte le società di tutti gli ETF, col peso in ciascuno: ogni
   zona ("tutte di A", "A e B", "A senza B", "in almeno due") si ritaglia qui, senza
   tornare al server e senza rilanciare l'analisi. */

/** Cosa si chiede a un ETF: la società deve esserci, non deve esserci, o è indifferente. */
export type FundState = "in" | "any" | "out";

export interface HoldingsFilter {
  states: Record<string, FundState>;
  /** In quanti fondi (fra quelli non esclusi) la società deve comparire, almeno. */
  minFunds: number;
}

/** Sotto questa somma dei pesi lo snapshot non è il fondo intero: lo stesso 99 del server. */
const FULL_COVERAGE_PCT = 99;

const stateOf = (filter: HoldingsFilter, id: string): FundState => filter.states[id] ?? "any";

/**
 * Il minimo di fondi davvero richiesto: chi è "Contiene" conta comunque, e non si
 * chiede più dei fondi rimasti dopo le esclusioni (sarebbe una zona vuota per finta).
 */
export function effectiveMinFunds(filter: HoldingsFilter, ids: string[]): number {
  const inside = ids.filter((id) => stateOf(filter, id) === "in").length;
  const counted = ids.filter((id) => stateOf(filter, id) !== "out").length;
  return Math.max(inside, Math.min(Math.max(1, filter.minFunds), Math.max(counted, 1)));
}

/** Con due ETF la domanda è la loro intersezione; con di più si parte da "in almeno due". */
export function defaultFilter(ids: string[]): HoldingsFilter {
  if (ids.length === 2) return { states: { [ids[0]]: "in", [ids[1]]: "in" }, minFunds: 1 };
  return { states: Object.fromEntries(ids.map((id) => [id, "any" as FundState])), minFunds: Math.min(2, Math.max(ids.length, 1)) };
}

/** Le società di una coppia: entrambe "Contiene", gli altri indifferenti. */
export function pairFilter(ids: string[], a: string, b: string): HoldingsFilter {
  return { states: Object.fromEntries(ids.map((id) => [id, (id === a || id === b ? "in" : "any") as FundState])), minFunds: 1 };
}

export function weightsOf(company: ComparedHolding): Record<string, number> {
  return Object.fromEntries(company.per_etf.map((item) => [item.card_id, item.weight_pct]));
}

/** Le società della zona: in tutti i "Contiene", in nessun "Esclude", in almeno N fondi. */
export function filterHoldings(companies: ComparedHolding[], ids: string[], filter: HoldingsFilter): ComparedHolding[] {
  const inside = ids.filter((id) => stateOf(filter, id) === "in");
  const outside = ids.filter((id) => stateOf(filter, id) === "out");
  const counted = ids.filter((id) => stateOf(filter, id) !== "out");
  const minFunds = effectiveMinFunds(filter, ids);
  return companies.filter((company) => {
    const weights = weightsOf(company);
    if (inside.some((id) => !(id in weights))) return false;
    if (outside.some((id) => id in weights)) return false;
    return counted.filter((id) => id in weights).length >= minFunds;
  });
}

interface FundTotal {
  /** Somma dei pesi, dentro quell'ETF, delle società della zona. */
  weight: number;
  /** Quante delle società della zona l'ETF contiene. */
  count: number;
}

/** "Pesano il 25% del Momentum e l'80% del Semiconduttori": il totale per ETF della zona. */
export function regionTotals(rows: ComparedHolding[], ids: string[]): Record<string, FundTotal> {
  const totals: Record<string, FundTotal> = Object.fromEntries(ids.map((id) => [id, { weight: 0, count: 0 }]));
  for (const row of rows) {
    for (const item of row.per_etf) {
      const total = totals[item.card_id];
      if (!total) continue;
      total.weight += item.weight_pct;
      total.count += 1;
    }
  }
  return totals;
}

/** Ordine della tabella: per peso in un ETF (chi non c'è va in fondo), o per somma dei pesi. */
export function sortHoldings(rows: ComparedHolding[], ids: string[], sortBy: string | null): ComparedHolding[] {
  const sum = (company: ComparedHolding) => company.per_etf
    .filter((item) => ids.includes(item.card_id))
    .reduce((total, item) => total + item.weight_pct, 0);
  const weightIn = (company: ComparedHolding) => company.per_etf.find((item) => item.card_id === sortBy)?.weight_pct ?? -1;
  return [...rows].sort((a, b) => (sortBy ? weightIn(b) - weightIn(a) : 0) || sum(b) - sum(a) || a.name.localeCompare(b.name, "it"));
}

function joinNames(names: string[], conjunction: "e" | "o"): string {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} ${conjunction} ${names[names.length - 1]}`;
}

/** La zona scelta, a parole: "Società presenti in Momentum e in Semiconduttori, ma non in Value". */
export function describeFilter(filter: HoldingsFilter, ids: string[], nameOf: (id: string) => string): string {
  const inside = ids.filter((id) => stateOf(filter, id) === "in").map(nameOf);
  const outside = ids.filter((id) => stateOf(filter, id) === "out").map(nameOf);
  const counted = ids.filter((id) => stateOf(filter, id) !== "out").length;
  const minFunds = effectiveMinFunds(filter, ids);
  const extra = minFunds - inside.length;
  let text: string;
  if (inside.length === 1 && extra === 0) text = `Tutte le società di ${inside[0]}`;
  else if (inside.length && extra === 0) text = `Società presenti ${joinNames(inside.map((name) => `in ${name}`), "e")}`;
  else if (inside.length) text = `Società di ${joinNames(inside, "e")} presenti anche in almeno ${extra === 1 ? "un altro fondo" : `${extra} altri fondi`}`;
  else if (minFunds >= counted && counted > 1) text = `Società presenti in tutti i ${counted} fondi`;
  else if (minFunds === 1) text = "Tutte le società dei fondi";
  else text = `Società presenti in almeno ${minFunds} fondi`;
  if (!outside.length) return text;
  const excluded = joinNames(outside, "o");
  // "Tutte le società di A, ma non in B" si legge male: sono quelle di A che B non ha.
  if (inside.length === 1 && extra === 0) return `Società di ${inside[0]} che non sono in ${excluded}`;
  if (!inside.length && minFunds === 1) return `Società che non sono in ${excluded}`;
  return `${text}, ma non in ${excluded}`;
}

/** Gli ETF con lo snapshot incompleto: lì una società può mancare solo perché non è elencata. */
export function partialFunds(etfs: ComparedEtf[]): ComparedEtf[] {
  return etfs.filter((etf) => etf.has_holdings && (etf.weight_sum ?? 0) < FULL_COVERAGE_PCT);
}
