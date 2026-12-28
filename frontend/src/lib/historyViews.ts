import { shiftIsoDate, todayIsoDate } from "./dates";
import type { TradeHistoryRange } from "../api/portfolios";
import type { ChartRow } from "../components/charts/chartUtils";
import type { PortfolioHistoryPoint } from "../types/wealth";

/**
 * Le finestre dell'andamento. "max" è tutta la storia: per il valore di un
 * portafoglio dalla prima operazione, per una quotazione dal primo prezzo.
 */
export const HISTORY_PERIODS = [
  { key: "1m", label: "1M" },
  { key: "3m", label: "3M" },
  { key: "6m", label: "6M" },
  { key: "ytd", label: "YTD" },
  { key: "1y", label: "1A" },
  { key: "3y", label: "3A" },
  { key: "5y", label: "5A" },
  { key: "max", label: "Max" },
] as const;

export type HistoryPeriod = (typeof HISTORY_PERIODS)[number]["key"];

const OFFSETS: Partial<Record<HistoryPeriod, { years?: number; months?: number }>> = {
  "1m": { months: 1 },
  "3m": { months: 3 },
  "6m": { months: 6 },
  "1y": { years: 1 },
  "3y": { years: 3 },
  "5y": { years: 5 },
};

/** Alcune finestre soltanto, nell'ordine di sempre: un grafico più stretto ne mostra meno. */
export function historyPeriods(keys: readonly HistoryPeriod[]) {
  return HISTORY_PERIODS.filter((period) => keys.includes(period.key));
}

/**
 * Undefined per "Max". Vale per l'andamento di un portafoglio, che senza inizio
 * parte dalla prima operazione; per una quotazione usare tradeHistoryRange.
 */
export function periodStart(
  period: HistoryPeriod,
  today: string = todayIsoDate(),
): string | undefined {
  if (period === "max") return undefined;
  if (period === "ytd") return `${today.slice(0, 4)}-01-01`;
  return shiftIsoDate(today, OFFSETS[period] ?? {});
}

/**
 * I periodi di un grafico di quotazione e acquisti: quelli dell'andamento più
 * "Operazioni", il tratto in cui ci sono i tuoi movimenti (dalla prima
 * operazione, con un mese di respiro prima).
 */
export type TradePeriod = HistoryPeriod | "trades";

const TRADES_PERIOD = { key: "trades", label: "Operazioni" } as const;

/** Le finestre da offrire: "Operazioni" solo per uno strumento su cui hai operato. */
export function tradePeriods(
  hasTrades: boolean,
  keys: readonly HistoryPeriod[] = HISTORY_PERIODS.map((period) => period.key),
): { key: TradePeriod; label: string }[] {
  return [...historyPeriods(keys), ...(hasTrades ? [TRADES_PERIOD] : [])];
}

/**
 * Il periodo tradotto per `trade-history`. "Max" chiede tutta la serie: senza
 * inizio l'endpoint parte dalla prima operazione (o dagli ultimi tre anni), che
 * è proprio "Operazioni", ma prima era anche "Max" e risultava più corto di "5A".
 */
export function tradeHistoryRange(
  period: TradePeriod,
  today: string = todayIsoDate(),
): TradeHistoryRange {
  if (period === "trades") return {};
  return period === "max" ? { allHistory: true } : { start: periodStart(period, today) };
}

export type HistoryView = "value" | "capital" | "return" | "gain";

/**
 * Rendimento cumulato dall'inizio della finestra, in percento, sull'indice TWR:
 * acquisti e vendite non lo muovono, e ogni giorno pesa uguale a prescindere
 * da quanto era investito.
 */
export function returnRows(
  points: PortfolioHistoryPoint[],
  series: string,
): ChartRow[] {
  const indexed = points.filter((point) => point.twr_index != null);
  const first = indexed[0]?.twr_index;
  if (!first) return [];
  return indexed.map((point) => ({
    date: point.date,
    [series]: round(((point.twr_index as number) / first - 1) * 100),
  }));
}

/**
 * Guadagno in euro dall'inizio della finestra, dividendi inclusi: valore meno
 * capitale investito piu' dividendi, meno lo stesso al primo giorno. Un
 * acquisto sposta valore e investito della stessa cifra e qui non si vede;
 * pesa per i soldi davvero investiti, a differenza del rendimento.
 */
export function gainRows(
  points: PortfolioHistoryPoint[],
  series: string,
): ChartRow[] {
  if (!points.length) return [];
  const gain = (point: PortfolioHistoryPoint) =>
    point.value_eur - point.net_invested_eur + point.dividends_eur;
  const first = gain(points[0]);
  return points.map((point) => ({
    date: point.date,
    [series]: round(gain(point) - first),
  }));
}

/**
 * Rendimento sul capitale dall'inizio della finestra, in percento: il guadagno
 * diviso il capitale mediamente investito (Modified Dietz). Il capitale di
 * partenza conta per tutto il periodo, ogni versamento dal giorno in cui
 * arriva. Come il guadagno in euro non ha i salti dei versamenti, ma pesa per
 * i soldi investiti: tre mesi con un milione contano piu' di due anni con
 * cinquantamila euro, al contrario del TWR.
 */
export function capitalReturnRows(
  points: PortfolioHistoryPoint[],
  series: string,
): ChartRow[] {
  if (!points.length) return [];
  const start = dayNumber(points[0].date);
  const gain = (point: PortfolioHistoryPoint) =>
    point.value_eur - point.net_invested_eur + point.dividends_eur;
  const firstGain = gain(points[0]);
  const base = points[0].value_eur;
  // Somma dei versamenti e somma dei versamenti per il giorno in cui arrivano:
  // il capitale medio a una data si ricava da queste due senza ripassare tutto.
  let flows = 0;
  let weighted = 0;
  let previousInvested = points[0].net_invested_eur;
  return points.map((point, index) => {
    const day = dayNumber(point.date) - start;
    if (index > 0) {
      const flow = point.net_invested_eur - previousInvested;
      flows += flow;
      weighted += flow * day;
      previousInvested = point.net_invested_eur;
    }
    if (day <= 0) return { date: point.date, [series]: 0 };
    const capital = base + flows - weighted / day;
    return {
      date: point.date,
      [series]: capital > 1e-9 ? round(((gain(point) - firstGain) / capital) * 100) : null,
    };
  });
}

/** L'ultimo valore della serie, o null. */
export function lastValue(rows: ChartRow[], series: string): number | null {
  const value = rows.at(-1)?.[series];
  return typeof value === "number" ? value : null;
}

function dayNumber(isoDate: string): number {
  return Date.parse(`${isoDate}T00:00:00Z`) / 86_400_000;
}

function round(value: number): number {
  return Math.round(value * 100) / 100;
}
