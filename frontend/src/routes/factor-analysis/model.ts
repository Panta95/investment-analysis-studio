import { formatNumber, formatPercent, formatSignedPercent, plural } from "../../lib/format";
import type { AnalysisFactor, FactorAnalysisRequest, FactorAnalysisResult, FactorDescription } from "../../types/factorAnalysis";
import type { FactorSeries } from "../../types/factors";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { PortfolioSummary } from "../../types/portfolio";

export const ROLES: Record<AnalysisFactor["role"], string> = {
  equity: "Azionario / mercato", rates: "Tassi / titoli di Stato", credit: "Credito", gold: "Materie prime / oro",
  fx: "Cambio", style: "Stile azionario", other: "Altro",
};

export const VIEWS = [
  { value: "results", label: "Risultati" },
  { value: "contributions", label: "Contributi" },
  { value: "scenarios", label: "Scenari" },
  { value: "reliability", label: "Affidabilità" },
] as const;
export type View = typeof VIEWS[number]["value"];

/** I collegamenti di prima (`?view=attribution`, `#factor-scenarios`) aprono ancora la scheda giusta. */
export function viewFrom(param: string | null, hash: string): View {
  const legacy = hash === "#factor-attribution" ? "contributions" : hash === "#factor-scenarios" ? "scenarios" : null;
  const value = param === "attribution" ? "contributions" : param ?? legacy;
  return VIEWS.find((item) => item.value === value)?.value ?? "results";
}

export const blank = (role: AnalysisFactor["role"]): AnalysisFactor => ({ source: "card", id: "", role });

export function emptyRequest(portfolioId = "", perspective: FactorAnalysisRequest["perspective"] = "actual_history"): FactorAnalysisRequest {
  return {
    portfolio_id: portfolioId, perspective, model: "benchmark", currency: "EUR", frequency: "monthly", start: null, end: null,
    rebalancing: "monthly", rolling_window: 60, factors: [blank("equity")], include_momentum: true,
    risk_free_series_id: null, risk_free_revision_id: null,
  };
}

/** Cambiare tipo di modello riparte dai suoi valori: French in USD, mensile, con i suoi fattori. */
export function withModel(request: FactorAnalysisRequest, model: FactorAnalysisRequest["model"]): FactorAnalysisRequest {
  const factors = model === "french" ? [] : model === "benchmark" ? [request.factors.find((f) => f.id) ?? blank("equity")]
    : request.factors.length >= 2 ? request.factors : [...request.factors, ...[blank("equity"), blank("rates")].slice(request.factors.length)];
  return {
    ...request, model, factors: model === "benchmark" ? factors.slice(0, 1) : factors,
    currency: model === "french" ? "USD" : request.model === "french" ? "EUR" : request.currency,
    frequency: model === "french" ? "monthly" : request.frequency,
    rolling_window: model === "french" ? (request.include_momentum ? 84 : 60) : request.model === "french" ? 60 : request.rolling_window,
    risk_free_series_id: model === "french" || request.model === "french" ? null : request.risk_free_series_id,
    risk_free_revision_id: model === "french" || request.model === "french" ? null : request.risk_free_revision_id,
  };
}

export const factorCount = (request: FactorAnalysisRequest) =>
  request.model === "french" ? (request.include_momentum ? 6 : 5) : request.factors.filter((f) => f.id).length;

/** Il minimo di periodi del backend (`minimum_observations`). */
export const minimumFor = (frequency: FactorAnalysisRequest["frequency"], count: number) =>
  Math.max(frequency === "monthly" ? 36 : 52, 10 * (Math.max(count, 1) + 1));

export const periodWord = (frequency: FactorAnalysisRequest["frequency"], count = 2) =>
  frequency === "monthly" ? (count === 1 ? "mese" : "mesi") : (count === 1 ? "settimana" : "settimane");

export const WINDOW_PRESETS = { monthly: [36, 48, 60, 84, 120], weekly: [52, 104, 156, 260] } as const;

/** Pronta per un calcolo: portafoglio e fattori obbligatori scelti. */
export function isComplete(request: FactorAnalysisRequest) {
  if (!request.portfolio_id) return false;
  if (request.model === "french") return true;
  const chosen = request.factors.filter((f) => f.id).length;
  return request.model === "benchmark" ? chosen === 1 : chosen >= 2;
}

/** La forma confrontabile di una configurazione: senza fonti vuote e con i nulli uniformi. */
export function fingerprint(request: FactorAnalysisRequest) {
  return JSON.stringify({
    ...request, start: request.start || null, end: request.end || null,
    factors: request.factors.filter((f) => f.id).map((f) => ({ source: f.source, id: f.id, role: f.role, revision_id: f.revision_id ?? null })),
    risk_free_series_id: request.risk_free_series_id || null, risk_free_revision_id: request.risk_free_revision_id || null,
  });
}

/** Il nome breve di una fonte: il ticker della scheda o il nome della serie. */
export function sourceName(factor: Pick<AnalysisFactor, "source" | "id">, cards: InstrumentCardSummary[], series: FactorSeries[]) {
  if (factor.source === "card") {
    const card = cards.find((item) => item.id === factor.id);
    return card ? card.canonical_symbol || card.name || factor.id : factor.id;
  }
  return series.find((item) => item.id === factor.id)?.metadata.name ?? factor.id;
}

const FRENCH = ["mercato", "size", "value", "redditività", "investimento"];

export function listJoin(items: string[]) {
  return items.length <= 1 ? items.join("") : `${items.slice(0, -1).join(", ")} e ${items[items.length - 1]}`;
}

export const PERSPECTIVE_PILL: Record<FactorAnalysisRequest["perspective"], string> = {
  actual_history: "storico effettivo", current_composition: "composizione di oggi, simulata", model: "simulazione del modello",
};

export function modelText(request: FactorAnalysisRequest) {
  if (request.model === "french") return `azioni French, ${request.include_momentum ? 6 : 5} fattori`;
  const count = factorCount(request);
  return request.model === "benchmark" ? "un benchmark" : `multi-asset, ${plural(count, "fattore", "fattori")}`;
}

export function measureText(request: FactorAnalysisRequest, monetaryName?: string | null) {
  const frequency = request.frequency === "monthly" ? "mensile" : "settimanale";
  const currency = request.currency === "EUR" ? "in euro" : "in dollari";
  const monetary = request.model === "french" ? "oltre l'RF USA" : monetaryName ? `oltre ${monetaryName}` : "rendimenti totali";
  return `${frequency} · ${currency} · ${monetary}`;
}

/** La domanda in chiaro a cui risponde l'analisi, sotto il titolo. */
export function questionParts(request: FactorAnalysisRequest, portfolio: PortfolioSummary | undefined, names: string[]) {
  const target = portfolio?.name ?? "il portafoglio";
  const subject = request.perspective === "actual_history" ? `${target}, con le operazioni che hai fatto,`
    : request.perspective === "current_composition" ? `${target}, con la composizione di oggi,` : `il modello ${target}`;
  const verb = request.perspective === "actual_history" ? "si è mosso" : "si sarebbe mosso";
  const against = request.model === "french"
    ? `ai fattori French (${listJoin(request.include_momentum ? [...FRENCH, "momentum"] : FRENCH)})`
    : names.length ? listJoin(names) : "ai fattori scelti";
  return { subject, verb, against };
}

export function monthYear(value: string | null | undefined) {
  if (!value) return "";
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString("it-IT", { month: "long", year: "numeric" });
}

export const pValue = (value: number | null | undefined) => value == null ? "n.d." : value < 0.001 ? "< 0,001" : formatNumber(value, 3);

/** Diversa da zero se l'intervallo al 95 % non comprende lo zero. */
export const distinct = (low: number | null | undefined, high: number | null | undefined) =>
  low != null && high != null && (low > 0 || high < 0);

/** Una frase per fattore: di quanto si è mosso il portafoglio per ogni unità del fattore. */
export function sensitivityPhrase(factor: FactorDescription, estimate: number) {
  if (factor.unit === "basis_points") return { per: "+100 punti base", effect: formatSignedPercent(estimate * 10000, 2) };
  if (factor.kind === "macro_change") return { per: "+1 punto", effect: formatSignedPercent(estimate, 2) };
  return { per: "+1 %", effect: formatSignedPercent(estimate, 2) };
}

export const pp = (value: number, decimals = 1) => `${formatSignedPercent(value, decimals).replace(/\s?%$/, "")} pp`;

/**
 * L'avviso in cima alla pagina, uno solo: le obbligazioni lasciate fuori dalla
 * simulazione, poi i problemi del modello stimato. Gli altri stanno in Affidabilità.
 */
export function mainWarning(result: FactorAnalysisResult): string | null {
  const excluded = result.target.excluded ?? [];
  if (excluded.length) {
    const share = excluded.reduce((sum, item) => sum + item.weight_pct, 0);
    const kept = result.target.weights.length;
    return `${listJoin(excluded.map((item) => item.name))} ${excluded.length === 1 ? "resta" : "restano"} fuori dalla simulazione: obbligazioni dirette e certificati non hanno una serie di rendimenti adatta. ${kept === 1 ? "L'altro strumento sale" : `Gli altri ${kept} strumenti sono riproporzionati`} da ${formatPercent(100 - share, 0)} a ${formatPercent(100, 0)}.`;
  }
  if (result.fit.warnings.length) return result.fit.warnings[0];
  const vif = Object.values(result.diagnostics.vif).filter((value): value is number => value != null);
  if (vif.some((value) => value > 5)) return "Alcuni fattori si muovono quasi insieme (VIF oltre 5): le loro sensibilità sono instabili, anche con una quota spiegata alta.";
  if (!result.rolling.length) return `La finestra mobile di ${result.configuration.rolling_window} periodi è più lunga del campione (${result.fit.observations}): niente esposizioni nel tempo.`;
  return null;
}

/** Tutti gli avvisi, senza ripetizioni: vanno in Affidabilità › Metodo, limiti e avvertenze. */
export const allWarnings = (result: FactorAnalysisResult) => [...new Set([...result.fit.warnings, ...result.warnings])];

/** "03/11 alle 09:40", nell'ora locale. */
export function calculatedAt(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return `${date.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit" })} alle ${date.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}`;
}

/** Il tono di una cifra con segno: quasi zero resta neutra (niente "−0,0" in rosso). */
export const tone = (value: number | null | undefined, decimals = 1) =>
  value == null || Math.abs(value) < 0.5 * 10 ** -decimals ? "" : value > 0 ? "gain" : "loss";

/**
 * I fattori col nome breve (il ticker della scheda) per frasi, grafici e
 * tabelle; il nome completo resta a parte per le etichette.
 */
export function withShortNames(result: FactorAnalysisResult, cards: InstrumentCardSummary[]) {
  const long: Record<string, string> = {};
  const factors = result.factors.map((factor) => {
    long[factor.key] = factor.name;
    const card = factor.selection.source === "card" ? cards.find((item) => item.id === factor.selection.id) : undefined;
    return card?.canonical_symbol ? { ...factor, name: card.canonical_symbol } : factor;
  });
  return { result: { ...result, factors }, long };
}
