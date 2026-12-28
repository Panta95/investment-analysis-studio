import { CHART_COLORS } from "../../components/charts/chartUtils";
import type { RefreshScope } from "../../api/refresh";
import type { AnalysisInstrument } from "../../lib/analysisPreset";
import { instrumentLeverage, leverageText } from "../../lib/analysisPreset";
import type { AnalysisResponse, InstrumentSummary } from "../../types/market";
import type { PortfolioSummary } from "../../types/portfolio";

/** Una voce della selezione, come sta nella barra in alto. */
export interface SelectionItem {
  id: string;
  kind: "instrument" | "model" | "benchmark" | "real";
  title: string;
  detail: string;
  color: string;
  dashed: boolean;
  leverage: number;
  instrument?: AnalysisInstrument;
  portfolio?: PortfolioSummary;
}

const REBALANCING: Record<string, string> = {
  daily: "ribilanciamento giornaliero",
  monthly: "ribilanciamento mensile",
  quarterly: "ribilanciamento trimestrale",
  yearly: "ribilanciamento annuale",
  none: "senza ribilanciamento",
};

function instrumentItem(instrument: AnalysisInstrument): SelectionItem {
  const leverage = instrumentLeverage(instrument);
  const name = instrument.displayName || instrument.symbol;
  return {
    id: instrument.id,
    kind: "instrument",
    title: instrument.label || (instrument.source === "card" && instrument.secondary ? instrument.secondary.split(" - ")[0] : "") || instrument.symbol,
    detail: leverage !== 1 ? `${name}, a leva ${leverageText(leverage)}` : name,
    color: "",
    dashed: leverage !== 1,
    leverage,
    instrument,
  };
}

function portfolioDetail(portfolio: PortfolioSummary, kind: SelectionItem["kind"]): string {
  if (kind === "real") return "portafoglio reale, rendimento TWR";
  const noun = kind === "benchmark" ? "benchmark" : "modello";
  if (portfolio.allocation_mode !== "weight") return `${noun} a quote`;
  return `${noun}, ${REBALANCING[portfolio.rebalancing ?? "daily"] ?? REBALANCING.daily}`;
}

function portfolioItem(id: string, portfolio: PortfolioSummary | undefined, loading: boolean): SelectionItem {
  const kind = portfolio?.kind === "real" ? "real" : portfolio?.kind === "benchmark" ? "benchmark" : "model";
  return {
    id,
    kind,
    title: portfolio?.name ?? (loading ? "Caricamento…" : "Non più disponibile"),
    detail: portfolio ? portfolioDetail(portfolio, kind) : "",
    color: "",
    dashed: false,
    leverage: 1,
    portfolio,
  };
}

/** La selezione nell'ordine della barra: prima gli strumenti, poi i portafogli.
 *  Il colore segue la posizione, la stessa delle curve del grafico. */
export function selectionItems(
  instruments: AnalysisInstrument[],
  portfolioIds: string[],
  portfolios: PortfolioSummary[],
  portfoliosLoading: boolean,
): SelectionItem[] {
  const items = [
    ...instruments.map(instrumentItem),
    ...portfolioIds.map((id) => portfolioItem(id, portfolios.find((item) => item.id === id), portfoliosLoading)),
  ];
  return items.map((item, index) => ({ ...item, color: CHART_COLORS[index % CHART_COLORS.length] }));
}

/** Le serie di un calcolo, con nomi, colori e tratto. */
interface SeriesView {
  seriesInfo: Record<string, InstrumentSummary>;
  allSeriesKeys: string[];
  /** Le voci del confronto, senza le posizioni mostrate a parte. */
  topKeys: string[];
  seriesLabels: Record<string, string>;
  seriesColors: Record<string, string>;
  /** Tratteggiate: le copie a leva e le posizioni di un portafoglio. */
  dashedKeys: Set<string>;
}

export function seriesView(analysis: AnalysisResponse | null): SeriesView {
  const seriesInfo: Record<string, InstrumentSummary> = {};
  for (const item of analysis?.instruments ?? []) seriesInfo[item.analysis_key ?? item.symbol] = item;
  const allSeriesKeys = analysis?.requested_symbols ?? [];
  const topKeys = allSeriesKeys.filter((key) => !seriesInfo[key]?.parent_key);
  const seriesLabels: Record<string, string> = {};
  for (const [key, item] of Object.entries(seriesInfo)) seriesLabels[key] = item.label ?? item.display_name ?? key;
  // Il colore segue la posizione nella selezione, la stessa della barra in alto:
  // nascondere una curva non ne ripinge un'altra. Le posizioni di un portafoglio
  // prendono il suo colore e si distinguono per il tratto.
  const seriesColors: Record<string, string> = {};
  topKeys.forEach((key, index) => { seriesColors[key] = CHART_COLORS[index % CHART_COLORS.length]; });
  for (const key of allSeriesKeys) {
    const parent = seriesInfo[key]?.parent_key;
    if (parent) seriesColors[key] = seriesColors[parent] ?? CHART_COLORS[0];
  }
  const dashedKeys = new Set(allSeriesKeys.filter((key) =>
    seriesInfo[key]?.parent_key || (seriesInfo[key]?.leverage ?? 1) !== 1));
  return { seriesInfo, allSeriesKeys, topKeys, seriesLabels, seriesColors, dashedKeys };
}

/** Le posizioni di portafoglio comparse con questo calcolo: nascono nascoste,
 *  perché un modello da dieci schede acceso tutto insieme rende il grafico
 *  illeggibile. Solo le nuove: chi ne ha accesa una non se la ritrova spenta. */
export function freshComponentKeys(previous: AnalysisResponse | null, next: AnalysisResponse): string[] {
  const known = new Set(previous?.requested_symbols ?? []);
  return next.instruments
    .filter((item) => item.parent_key)
    .map((item) => item.analysis_key ?? item.symbol)
    .filter((key) => !known.has(key));
}

/** Le schede fra gli strumenti, una volta sola: le sole che possono avere una
 *  composizione da confrontare. La copia a leva non conta. */
export function cardIdsOf(instruments: AnalysisInstrument[]): string[] {
  return Array.from(new Set(instruments
    .map((instrument) => instrument.cardId)
    .filter((cardId): cardId is string => Boolean(cardId))));
}

/** Il simbolo da aggiornare per uno strumento senza scheda. */
export function refreshSymbol(instrument: AnalysisInstrument) {
  return { provider: instrument.provider, symbol: instrument.symbol, item_range: instrument.itemRange ?? null };
}

/** Lo scope dell'aggiornamento: tutte le voci, anche quelle nascoste nel grafico. */
export function analysisScope(instruments: AnalysisInstrument[], portfolioIds: string[]): RefreshScope {
  const seen = new Set<string>();
  const symbols = instruments
    .filter((instrument) => !instrument.cardId)
    .filter((instrument) => {
      const key = `${instrument.provider}:${instrument.symbol.toUpperCase()}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .map(refreshSymbol);
  return { portfolio_ids: portfolioIds, card_ids: cardIdsOf(instruments), symbols };
}

/** La selezione con una voce in più. Se lo stesso simbolo c'è già e quello che
 *  arriva porta una scheda (o il listing scelto) che quello in elenco non ha, la
 *  voce si arricchisce: senza la scheda la sovrapposizione della composizione
 *  non si abilita. Altrimenti l'elenco resta lo stesso oggetto. */
export function withInstrument(current: AnalysisInstrument[], instrument: AnalysisInstrument): AnalysisInstrument[] {
  const found = current.find((item) => item.id === instrument.id);
  if (!found) return [...current, instrument];
  const enrichCard = Boolean(instrument.cardId) && !found.cardId;
  const enrichListing = instrument.itemRange != null && instrument.itemRange !== found.itemRange;
  if (!enrichCard && !enrichListing) return current;
  return current.map((item) => item.id === found.id ? {
    ...item,
    displayName: instrument.displayName,
    secondary: instrument.secondary,
    ...(enrichCard ? { cardId: instrument.cardId, source: instrument.source } : {}),
    ...(enrichListing ? { itemRange: instrument.itemRange } : {}),
  } : item);
}
