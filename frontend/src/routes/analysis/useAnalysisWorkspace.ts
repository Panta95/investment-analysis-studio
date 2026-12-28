import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { compareAnalysis, getMaxStartDate } from "../../api/analysis";
import { getInstrumentCard } from "../../api/instruments";
import { listPortfolios } from "../../api/portfolios";
import { streamRefresh } from "../../api/refresh";
import { useAuth } from "../../auth/AuthContext";
import { useHistoryRefresh } from "../../history/HistoryProvider";
import { useAnalysisConfiguration } from "../../hooks/useAnalysisConfiguration";
import { useRefresh } from "../../hooks/useRefresh";
import type { AnalysisInstrument, AnalysisPreset } from "../../lib/analysisPreset";
import { createInstrument, instrumentLeverage, leverageText, MAX_LEVERAGE } from "../../lib/analysisPreset";
import { parseIsoDate, shiftIsoDate } from "../../lib/dates";
import { downloadText } from "../../lib/downloads";
import { errorMessage } from "../../lib/format";
import { analysisSourceForCard } from "../../lib/instrumentDisplay";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { AnalysisResponse, RollingWindowPosition, RollingWindowUnit } from "../../types/market";
import type { PortfolioSummary } from "../../types/portfolio";
import {
  metricsToCsv,
  type PeriodPreset,
  type ResultTab,
  RESULT_TABS,
  toAnalysisInputs,
  toPortfolioInputs
} from "./model";
import {
  analysisScope,
  cardIdsOf,
  freshComponentKeys,
  refreshSymbol,
  selectionItems,
  seriesView,
  withInstrument
} from "./selection";
import { useHoldingsComparison } from "./useHoldingsComparison";
import { usePriceCoverage } from "./usePriceCoverage";
import { useSavedAnalyses } from "./useSavedAnalyses";

interface Overrides {
  position?: RollingWindowPosition;
  windowValue?: number;
  windowUnit?: RollingWindowUnit;
}

/**
 * Lo stato del Confronto: la selezione (strumenti e portafogli), periodo e
 * parametri, il calcolo e l'aggiornamento dei prezzi. Le analisi salvate, la
 * copertura dei prezzi e la sovrapposizione delle composizioni hanno un hook
 * ciascuno; la ricerca delle voci da aggiungere sta nel pannello "Aggiungi", la
 * sessione Morningstar in "Copertura e fonti".
 */
export function useAnalysisWorkspace() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tab: ResultTab = RESULT_TABS.some((item) => item.value === searchParams.get("result"))
    ? (searchParams.get("result") as ResultTab) : "returns";
  const requestedCard = searchParams.get("card");
  // "Confronta in Analisi" di un modello: lo aggiunge alla selezione.
  const requestedPortfolio = searchParams.get("portfolio");
  function chooseTab(value: ResultTab) {
    const next = new URLSearchParams(searchParams);
    next.set("result", value);
    setSearchParams(next, { replace: true });
  }
  const { canDelete, isAdmin, user } = useAuth();
  const config = useAnalysisConfiguration(user!.id);
  const {
    instruments, setInstruments, selectedPortfolioIds, setSelectedPortfolioIds, componentPortfolioIds,
    setComponentPortfolioIds, startDate, setStartDate, endDate, setEndDate, selectedPeriodPreset,
    setSelectedPeriodPreset, maxRangeStrategy, setMaxRangeStrategy, rollingWindowValue, setRollingWindowValue,
    rollingWindowUnit, setRollingWindowUnit, rollingWindowPosition, setRollingWindowPosition, currencyMode,
    setCurrencyMode, hiddenKeys, setHiddenKeys, savedName, setSavedName,
  } = config;
  const [portfolioLoading, setPortfolioLoading] = useState(true);
  const [portfolioOptions, setPortfolioOptions] = useState<PortfolioSummary[]>([]);
  const { coverageById, loadCoverage, loadAllCoverages, copyCoverage, dropCoverage } = usePriceCoverage();
  const [computedSignature, setComputedSignature] = useState("");
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const refresh = useRefresh();
  // Quale riga si sta aggiornando da sola: un id, perché aggiornare una voce non
  // deve spegnere le altre.
  const [refreshingId, setRefreshingId] = useState<string | null>(null);
  const instrumentRefreshes = useRef(new Set<AbortController>());
  useEffect(() => () => {
    for (const controller of instrumentRefreshes.current) controller.abort();
    instrumentRefreshes.current.clear();
  }, []);
  const [priceRefreshMessage, setPriceRefreshMessage] = useState("");
  const [maxRangeLoading, setMaxRangeLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const empty = !instruments.length && !selectedPortfolioIds.length;
  const savedAnalyses = useSavedAnalyses({
    savedName, setSavedName, currentPreset, empty, applyPreset, clearSelection, setError, setNotice,
  });

  const analysisSequence = useRef(0);
  useHistoryRefresh(() => {
    analysisSequence.current++;
    setComputedSignature("");
    setLoading(false);
    if (selectedPortfolioIds.length) setError("I dati dei portafogli sono cambiati. Ricalcola il confronto; la selezione è conservata.");
    void loadPortfolioOptions();
  });

  useEffect(() => {
    void loadAllCoverages(instruments);
    void savedAnalyses.loadSaved();
    void loadPortfolioOptions();
  }, []);

  useEffect(() => {
    if (!requestedPortfolio) return;
    setSelectedPortfolioIds((current) =>
      current.includes(requestedPortfolio) ? current : [...current, requestedPortfolio],
    );
  }, [requestedPortfolio]);

  useEffect(() => {
    if (!requestedCard) return;
    let cancelled = false;
    getInstrumentCard(requestedCard).then(
      (card) => { if (!cancelled) addCard(card); },
      (current) => { if (!cancelled) setError(errorMessage(current)); },
    );
    return () => { cancelled = true; };
  }, [requestedCard]);

  // ---------------------------------------------------------------------
  // Le serie del calcolo e la selezione, come la mostra la barra

  const series = useMemo(() => seriesView(analysis), [analysis]);
  const { allSeriesKeys } = series;
  const visibleKeys = useMemo(() => allSeriesKeys.filter((key) => !hiddenKeys.has(key)), [allSeriesKeys, hiddenKeys]);
  const selection = useMemo(
    () => selectionItems(instruments, selectedPortfolioIds, portfolioOptions, portfolioLoading),
    [instruments, selectedPortfolioIds, portfolioOptions, portfolioLoading],
  );
  const cardIdsInView = useMemo(() => cardIdsOf(instruments), [instruments]);
  const holdingsComparison = useHoldingsComparison(cardIdsInView);

  function signature(overrides: Overrides = {}) {
    return JSON.stringify([
      toAnalysisInputs(instruments),
      toPortfolioInputs(selectedPortfolioIds, componentPortfolioIds),
      startDate,
      endDate,
      overrides.windowValue ?? rollingWindowValue,
      overrides.windowUnit ?? rollingWindowUnit,
      overrides.position ?? rollingWindowPosition,
      currencyMode,
    ]);
  }
  const stale = Boolean(analysis) && computedSignature !== signature();

  async function loadAnalysis(overrides: Overrides = {}) {
    const ticket = ++analysisSequence.current;
    if (empty) {
      setError("Aggiungi almeno uno strumento o un portafoglio.");
      return;
    }
    setLoading(true);
    setError("");
    setNotice("");
    try {
      const payload = await compareAnalysis({
        instruments: toAnalysisInputs(instruments),
        portfolios: toPortfolioInputs(selectedPortfolioIds, componentPortfolioIds),
        start_date: startDate,
        end_date: endDate,
        rolling_window_value: overrides.windowValue ?? rollingWindowValue,
        rolling_window_unit: overrides.windowUnit ?? rollingWindowUnit,
        rolling_window_position: overrides.position ?? rollingWindowPosition,
        currency_mode: currencyMode,
      });
      if (ticket !== analysisSequence.current) return;
      const freshComponents = freshComponentKeys(analysis, payload);
      setAnalysis(payload);
      setComputedSignature(signature(overrides));
      if (freshComponents.length) setHiddenKeys((current) => new Set([...current, ...freshComponents]));
    } catch (current) {
      if (ticket === analysisSequence.current) setError(errorMessage(current));
    } finally {
      if (ticket === analysisSequence.current) setLoading(false);
    }
  }

  /** La finestra mobile si cambia dalla card: con risultati aggiornati si ricalcola subito. */
  function chooseWindow(value: number, unit: RollingWindowUnit) {
    const fresh = Boolean(analysis) && !stale;
    setRollingWindowValue(value);
    setRollingWindowUnit(unit);
    if (fresh) void loadAnalysis({ windowValue: value, windowUnit: unit });
  }

  function choosePosition(position: RollingWindowPosition) {
    const fresh = Boolean(analysis) && !stale;
    setRollingWindowPosition(position);
    if (fresh) void loadAnalysis({ position });
  }

  async function loadPortfolioOptions() {
    setPortfolioLoading(true);
    try {
      setPortfolioOptions((await listPortfolios()).results);
    } catch {
      // I portafogli sono facoltativi: un errore non blocca il confronto.
      setPortfolioOptions([]);
    } finally {
      setPortfolioLoading(false);
    }
  }

  function toggleSeries(key: string) {
    setHiddenKeys((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      // Almeno una voce resta a schermo: senza, il grafico non avrebbe una
      // legenda da cui riaccenderle.
      else if (allSeriesKeys.some((other) => other !== key && !next.has(other))) next.add(key);
      return next;
    });
  }

  function togglePortfolio(portfolioId: string) {
    setSelectedPortfolioIds((current) =>
      current.includes(portfolioId) ? current.filter((id) => id !== portfolioId) : [...current, portfolioId]);
    // Togliere un portafoglio spegne anche le sue posizioni.
    setComponentPortfolioIds((current) => current.filter((id) => id !== portfolioId));
  }

  function togglePortfolioComponents(portfolioId: string) {
    setComponentPortfolioIds((current) =>
      current.includes(portfolioId) ? current.filter((id) => id !== portfolioId) : [...current, portfolioId]);
  }

  // ---------------------------------------------------------------------
  // Prezzi

  async function refreshPriceCache(force = false) {
    if (empty) return;
    setPriceRefreshMessage("");
    setError("");
    // I cambi servono: in euro una serie in dollari si ferma dove si ferma il tasso.
    const summary = await refresh.run(analysisScope(instruments, selectedPortfolioIds), { targets: ["history", "fx"], force });
    if (!summary) return;
    await loadAllCoverages(instruments);
    if (analysis) await loadAnalysis();
  }

  async function refreshOneInstrument(instrument: AnalysisInstrument) {
    const controller = new AbortController();
    instrumentRefreshes.current.add(controller);
    setRefreshingId(instrument.id);
    setPriceRefreshMessage("");
    setError("");
    try {
      const { results } = await streamRefresh({
        scope: instrument.cardId ? { card_ids: [instrument.cardId] } : { symbols: [refreshSymbol(instrument)] },
        targets: ["history"],
      }, () => { }, controller.signal);
      if (controller.signal.aborted) return;
      setPriceRefreshMessage(results[0]?.message ?? `${instrument.symbol}: aggiornamento non riuscito.`);
      await loadCoverage(instrument);
      if (analysis && !controller.signal.aborted) await loadAnalysis();
    } catch (current) {
      if (!controller.signal.aborted) setError(errorMessage(current));
    } finally {
      instrumentRefreshes.current.delete(controller);
      if (!controller.signal.aborted) setRefreshingId(null);
    }
  }

  // ---------------------------------------------------------------------
  // Periodo

  async function applyPeriodPreset(preset: PeriodPreset) {
    setSelectedPeriodPreset(preset.key);
    if (preset.type === "ytd") {
      setStartDate(`${parseIsoDate(endDate).year}-01-01`);
      return;
    }
    if (preset.type === "max") {
      if (empty) return;
      setMaxRangeLoading(true);
      setError("");
      try {
        const payload = await getMaxStartDate({
          instruments: toAnalysisInputs(instruments),
          portfolios: selectedPortfolioIds.map((portfolio_id) => ({ portfolio_id })),
          end_date: endDate,
          strategy: maxRangeStrategy,
        });
        setStartDate(payload.start_date);
      } catch (current) {
        setSelectedPeriodPreset("custom");
        setError(errorMessage(current));
      } finally {
        setMaxRangeLoading(false);
      }
      return;
    }
    if (preset.offset) setStartDate(shiftIsoDate(endDate, preset.offset));
  }

  function setCustomDates(start: string, end: string) {
    setSelectedPeriodPreset("custom");
    setStartDate(start);
    setEndDate(end);
  }

  // ---------------------------------------------------------------------
  // Le voci

  function addInstrument(input: Omit<AnalysisInstrument, "id"> | AnalysisInstrument) {
    const instrument = "id" in input ? input : createInstrument(input);
    const existing = instruments.find((item) => item.id === instrument.id);
    setInstruments((current) => withInstrument(current, instrument));
    if (!existing) void loadCoverage(instrument);
  }

  function addCard(card: InstrumentCardSummary) {
    // Si manda l'ISIN, non il securityID: è il codice che si legge nella tabella.
    // Il backend lo traduce nel listing preciso (services/price_symbols.py).
    const { provider, symbol } = analysisSourceForCard(card);
    if (!symbol) return;
    addInstrument({
      provider,
      symbol,
      displayName: card.name ?? symbol,
      label: card.canonical_symbol ?? card.isin ?? symbol,
      source: "card",
      cardId: card.id,
      secondary: [card.canonical_symbol, card.issuer, card.quote_type].filter(Boolean).join(" - "),
    });
  }

  /** Cambia la leva di una voce. L'id contiene la leva: se la stessa leva c'è
   *  già per lo stesso strumento la modifica non passa. */
  function setInstrumentLeverage(instrumentId: string, leverage: number): string | null {
    const current = instruments.find((item) => item.id === instrumentId);
    if (!current || instrumentLeverage(current) === leverage) return null;
    const { id: _previousId, ...rest } = current;
    const updated = createInstrument({ ...rest, leverage });
    if (instruments.some((item) => item.id === updated.id)) {
      return `${current.displayName || current.symbol} con leva ${leverageText(leverage)} è già nel confronto.`;
    }
    setInstruments((items) => items.map((item) => (item.id === instrumentId ? updated : item)));
    copyCoverage(instrumentId, updated.id, { move: true });
    return null;
  }

  /** Aggiunge la stessa voce con la prima leva intera libera (2×, 3×…). */
  function duplicateWithLeverage(instrumentId: string) {
    const current = instruments.find((item) => item.id === instrumentId);
    if (!current) return;
    const { id: _previousId, ...rest } = current;
    for (let leverage = 2; leverage <= MAX_LEVERAGE; leverage += 1) {
      const copy = createInstrument({ ...rest, leverage });
      if (instruments.some((item) => item.id === copy.id)) continue;
      setInstruments((items) => {
        const index = items.findIndex((item) => item.id === instrumentId);
        return [...items.slice(0, index + 1), copy, ...items.slice(index + 1)];
      });
      copyCoverage(instrumentId, copy.id);
      return;
    }
  }

  function removeInstrument(instrumentId: string) {
    setInstruments((current) => current.filter((item) => item.id !== instrumentId));
    dropCoverage(instrumentId);
  }

  // ---------------------------------------------------------------------
  // La selezione come analisi salvata

  function currentPreset(name: string): AnalysisPreset {
    return {
      id: "", name, instruments, portfolioIds: selectedPortfolioIds, componentPortfolioIds, startDate, endDate,
      selectedPeriodPreset, maxRangeStrategy, rollingWindowValue, rollingWindowUnit, rollingWindowPosition,
      currencyMode, hiddenKeys: [...hiddenKeys],
    };
  }

  /** Le voci di un'analisi salvata, con quelle sparite nel frattempo dette e non ignorate. */
  function applyPreset(preset: AnalysisPreset) {
    const known = new Set(portfolioOptions.map((portfolio) => portfolio.id));
    const missing = preset.portfolioIds.filter((id) => !known.has(id));
    setInstruments(preset.instruments);
    setSelectedPortfolioIds(preset.portfolioIds.filter((id) => known.has(id)));
    setComponentPortfolioIds(preset.componentPortfolioIds.filter((id) => known.has(id)));
    setStartDate(preset.startDate);
    setEndDate(preset.endDate);
    setSelectedPeriodPreset(preset.selectedPeriodPreset ?? "custom");
    setMaxRangeStrategy(preset.maxRangeStrategy ?? "newest");
    setRollingWindowValue(Number(preset.rollingWindowValue));
    setRollingWindowUnit(preset.rollingWindowUnit);
    setRollingWindowPosition(preset.rollingWindowPosition);
    setCurrencyMode(preset.currencyMode);
    setHiddenKeys(new Set(preset.hiddenKeys));
    setAnalysis(null);
    setComputedSignature("");
    setNotice("");
    setError(missing.length
      ? `${missing.length === 1 ? "Un portafoglio salvato" : `${missing.length} portafogli salvati`} in «${preset.name}» non esiste più ed è stato saltato.`
      : "");
    void loadAllCoverages(preset.instruments);
  }

  function clearSelection() {
    setInstruments([]);
    setSelectedPortfolioIds([]);
    setComponentPortfolioIds([]);
    setHiddenKeys(new Set());
    setAnalysis(null);
    setComputedSignature("");
    setError("");
    setNotice("");
  }

  function exportAnalysisJson() {
    if (!analysis) return;
    const stamp = analysis.analysis_period?.end_date ?? "analisi";
    downloadText(JSON.stringify(analysis, null, 2), `confronto-${stamp}.json`, "application/json");
  }

  function exportMetricsCsv() {
    if (!analysis) return;
    const stamp = analysis.analysis_period?.end_date ?? "analisi";
    downloadText(metricsToCsv(analysis.metrics), `confronto-misure-${stamp}.csv`, "text/csv;charset=utf-8");
  }

  return {
    config, tab, chooseTab, isAdmin, canDelete,
    instruments, selectedPortfolioIds, componentPortfolioIds, selection, empty,
    portfolioOptions, portfolioLoading,
    analysis, loading, error, setError, notice, stale, loadAnalysis, chooseWindow, choosePosition,
    ...series, visibleKeys, hiddenKeys, toggleSeries,
    addInstrument, addCard, removeInstrument, setInstrumentLeverage, duplicateWithLeverage,
    togglePortfolio, togglePortfolioComponents,
    applyPeriodPreset, setCustomDates, maxRangeLoading,
    refresh, refreshPriceCache, refreshOneInstrument, refreshingId, priceRefreshMessage, coverageById,
    cardIdsInView, ...holdingsComparison,
    ...savedAnalyses,
    exportAnalysisJson, exportMetricsCsv,
  };
}

export type AnalysisWorkspace = ReturnType<typeof useAnalysisWorkspace>;
