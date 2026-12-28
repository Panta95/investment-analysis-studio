import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  analyzeFactorModel,
  deleteFactorConfiguration,
  listFactorConfigurations,
  listFactorSeries,
  saveFactorConfiguration,
  updateFactorConfiguration
} from "../../api/factors";
import { listAllInstrumentCards } from "../../api/instruments";
import { listPortfolios } from "../../api/portfolios";
import { refreshFxRates } from "../../api/prices";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/ConfirmDialog";
import { useHistoryRefresh } from "../../history/HistoryProvider";
import { useFactorWorkspace, type FactorRun } from "../../hooks/useFactorWorkspace";
import { downloadJson } from "../../lib/downloads";
import { errorMessage } from "../../lib/format";
import type { FactorAnalysisRequest, FactorConfiguration } from "../../types/factorAnalysis";
import type { FactorSeries } from "../../types/factors";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { PortfolioSummary } from "../../types/portfolio";
import { emptyRequest, fingerprint, isComplete } from "./model";

type Busy = "" | "loading" | "calculate" | "save" | "delete" | "fx";

/**
 * Lo stato dell'Analisi fattoriale: la bozza della configurazione (con la
 * configurazione salvata da cui parte), l'ultimo calcolo e l'archivio che
 * serve al pannello. Un calcolo superato resta visibile, spento, finché non si
 * ricalcola.
 */
export function useFactorAnalysis() {
  const [params] = useSearchParams();
  const workspace = useFactorWorkspace();
  const { canDelete } = useAuth();
  const confirm = useConfirm();
  const [restored] = useState(() => workspace.read());
  const linked = params.get("portfolio");
  const linkedPerspective = params.get("perspective") as FactorAnalysisRequest["perspective"] | null;
  // Dalla regressione del portafoglio: il suo benchmark (una scheda) come unico fattore.
  const linkedBenchmark = params.get("benchmark");
  const linkedFrequency = params.get("frequency");
  // Un collegamento a un altro portafoglio (o con un benchmark) prevale sulla bozza della sessione.
  const sameTarget = !linked || (!linkedBenchmark && linked === restored?.request.portfolio_id && (!linkedPerspective || linkedPerspective === restored.request.perspective));
  const [request, setRequest] = useState<FactorAnalysisRequest>(() => {
    if (sameTarget && restored) return restored.request;
    const fresh = emptyRequest(linked ?? "", linkedPerspective === "model" ? "model" : linkedPerspective === "current_composition" ? "current_composition" : "actual_history");
    return linkedBenchmark ? {
      ...fresh,
      factors: [{ source: "card", id: linkedBenchmark, role: "equity" }],
      frequency: linkedFrequency === "weekly" ? "weekly" : "monthly",
      rolling_window: linkedFrequency === "weekly" ? 52 : fresh.rolling_window,
    } : fresh;
  });
  const [savedId, setSavedId] = useState<string | null>(() => sameTarget ? restored?.savedId ?? null : null);
  const [run, setRun] = useState<FactorRun | null>(() => sameTarget ? restored?.run ?? null : null);
  const [historyStale, setHistoryStale] = useState(false);
  const [portfolios, setPortfolios] = useState<PortfolioSummary[]>([]);
  const [cards, setCards] = useState<InstrumentCardSummary[]>([]);
  const [series, setSeries] = useState<FactorSeries[]>([]);
  const [configs, setConfigs] = useState<FactorConfiguration[]>([]);
  const [busy, setBusy] = useState<Busy>("loading");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const active = useRef<AbortController | null>(null);

  useEffect(() => { workspace.save(request, savedId); }, [workspace, request, savedId]);
  useEffect(() => { workspace.keep(run); }, [workspace, run]);

  useHistoryRefresh(() => {
    active.current?.abort(); active.current = null;
    setBusy(""); setHistoryStale(true);
    setNotice("I dati dei portafogli sono cambiati: ricalcola l'analisi. La configurazione è conservata.");
    void listPortfolios().then((page) => setPortfolios(page.results)).catch((cause) => setError(errorMessage(cause)));
  });

  useEffect(() => {
    let cancelled = false;
    Promise.all([listPortfolios(), listAllInstrumentCards({ status: "active" }), listFactorSeries(), listFactorConfigurations()]).then(([page, allCards, allSeries, saved]) => {
      if (cancelled) return;
      setPortfolios(page.results); setCards(allCards); setSeries(allSeries); setConfigs(saved);
      setRequest((current) => {
        const portfolio = page.results.find((item) => item.id === current.portfolio_id);
        return portfolio && portfolio.kind !== "real" && current.perspective !== "model" ? { ...current, perspective: "model" } : current;
      });
      setSavedId((current) => current && saved.some((item) => item.id === current) ? current : null);
    }).catch((cause) => { if (!cancelled) setError(errorMessage(cause)); })
      .finally(() => { if (!cancelled) setBusy(""); });
    return () => { cancelled = true; active.current?.abort(); };
  }, []);

  const saved = configs.find((item) => item.id === savedId) ?? null;
  const current = fingerprint(request);
  const dirty = saved ? current !== fingerprint(saved.configuration) : Boolean(request.portfolio_id);
  const stale = Boolean(run) && (historyStale || (current !== fingerprint(run!.request) && current !== fingerprint(run!.result.configuration)));
  const portfolio = portfolios.find((item) => item.id === request.portfolio_id);

  const calculate = useCallback(async (next?: FactorAnalysisRequest) => {
    const target = next ?? request;
    if (next) setRequest(next);
    if (!isComplete(target)) { setError("Scegli il portafoglio e i fattori prima di calcolare."); return; }
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    setBusy("calculate"); setError(""); setNotice("");
    try {
      const sent = { ...target, factors: target.factors.filter((f) => f.id) };
      const result = await analyzeFactorModel(sent, controller.signal);
      if (controller.signal.aborted) return;
      setRun({ result, request: sent }); setHistoryStale(false);
    } catch (cause) {
      if (!controller.signal.aborted) setError(errorMessage(cause));
    } finally {
      if (!controller.signal.aborted) setBusy("");
    }
  }, [request]);

  /** Con un calcolo aggiornato si salvano le revisioni dei fattori che ha usato. */
  function toSave() {
    return run && !stale ? run.result.configuration : { ...request, factors: request.factors.filter((f) => f.id) };
  }
  async function persist(work: () => Promise<FactorConfiguration>, message: string) {
    setBusy("save"); setError("");
    try {
      const value = await work();
      setConfigs((list) => [value, ...list.filter((item) => item.id !== value.id)]);
      setSavedId(value.id); setRequest(value.configuration); setNotice(message);
      return true;
    } catch (cause) { setError(errorMessage(cause)); return false; }
    finally { setBusy(""); }
  }
  const saveAs = (name: string) => persist(() => saveFactorConfiguration(name.trim(), toSave()), "Configurazione salvata con le revisioni dei fattori.");
  const saveChanges = () => saved
    ? persist(() => updateFactorConfiguration(saved.id, saved.name, toSave()), "Modifiche salvate.")
    : Promise.resolve(false);

  async function leaveDraft() {
    if (!dirty || !request.portfolio_id) return true;
    return confirm({
      title: "Modifiche non salvate",
      message: saved ? `Le modifiche a "${saved.name}" non sono salvate. Lasciarle?` : "Questa analisi non è salvata. Lasciarla?",
      confirmLabel: "Lascia le modifiche", danger: true,
    });
  }
  async function openConfig(config: FactorConfiguration) {
    if (config.id === savedId && !dirty) return;
    if (!await leaveDraft()) return;
    active.current?.abort();
    setRequest(config.configuration); setSavedId(config.id); setError(""); setNotice(""); setBusy("");
    setRun((previous) => previous && fingerprint(previous.result.configuration) === fingerprint(config.configuration) ? previous : null);
  }
  async function newAnalysis() {
    if (!await leaveDraft()) return false;
    active.current?.abort();
    setRequest(emptyRequest()); setSavedId(null); setRun(null); setError(""); setNotice(""); setBusy("");
    return true;
  }
  async function remove() {
    if (!saved) return;
    if (!await confirm({ title: "Elimina configurazione", message: `Eliminare "${saved.name}"? La bozza resta aperta.`, confirmLabel: "Elimina", danger: true })) return;
    setBusy("delete"); setError("");
    try {
      await deleteFactorConfiguration(saved.id);
      setConfigs((list) => list.filter((item) => item.id !== saved.id)); setSavedId(null);
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(""); }
  }
  async function refreshUsdFx() {
    setBusy("fx"); setError(""); setNotice("");
    try {
      const response = await refreshFxRates(["USD"]);
      const usd = response.results.find((item) => item.currency === "USD");
      if (!usd || usd.status === "error") setError(usd?.message || "Cambio USD/EUR non disponibile.");
      else setNotice(`USD/EUR: ${usd.message || "aggiornamento completato."} Ricalcola per usare la cache aggiornata.`);
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(""); }
  }
  function exportAnalysis() {
    if (run) downloadJson(run.result, `analisi-fattoriale-${run.result.configuration.portfolio_id}.json`);
  }

  const factorCards = useMemo(() => cards.filter((card) => ["etf", "fund", "stock", "index"].includes(card.instrument_type)), [cards]);

  return {
    request, setRequest, savedId, saved, configs, dirty, run, stale, historyStale, portfolio, portfolios, cards, factorCards, series,
    busy, error, notice, setError, canDelete,
    calculate, saveAs, saveChanges, openConfig, newAnalysis, remove, refreshUsdFx, exportAnalysis,
  };
}

export type FactorAnalysis = ReturnType<typeof useFactorAnalysis>;
