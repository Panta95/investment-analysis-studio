import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { listInstrumentCards } from "../../api/instruments";
import { listTargetModels } from "../../api/targetModels";
import {
  getPortfolio,
  getPortfolioComposition,
  getPortfolioHistory,
  getPortfolioPerformance,
  listPortfolios,
  updatePortfolio
} from "../../api/portfolios";
import {
  deleteTransaction,
  dismissCouponSuggestion,
  getCouponSuggestions,
  listTransactions
} from "../../api/transactions";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/ConfirmDialog";
import type { NameAndDescription } from "../../components/EditDetailsButton";
import type { ModelOption } from "./InvestPanel";
import type { BenchmarkOption } from "../../components/ValueHistoryPanel";
import { useHistoryDraft, useHistoryRefresh } from "../../history/HistoryProvider";
import { QUOTES_UPDATED, useRefresh } from "../../hooks/useRefresh";
import { buildBenchmarkOptions, decodeBenchmark } from "../../lib/benchmarks";
import { errorMessage, formatDate } from "../../lib/format";
import { transactionTypeLabel } from "../../lib/labels";
import { targetKey, targetOptions, targetSelection } from "../../lib/targetOptions";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { PortfolioComposition, PortfolioDetail } from "../../types/portfolio";
import type { TargetModel } from "../../types/targetModels";
import type { CouponSuggestion, PortfolioPerformance, Transaction } from "../../types/wealth";
import { COMPANIES_STEP, TABS, Tab, chartCard, couponKey, followableModels } from "./model";
import { useTransactionEntry } from "./useTransactionEntry";

/** Il dettaglio di un portafoglio reale: dati, cedole proposte, scelte ricordate
 *  (benchmark, modello, PAC) e aggiornamenti. Il modulo delle operazioni ha un
 *  hook suo, `useTransactionEntry`. */
export function useRealPortfolioDetail() {
  const { portfolioId } = useParams();
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [portfolio, setPortfolio] = useState<PortfolioDetail | null>(null);
  const [performance, setPerformance] = useState<PortfolioPerformance | null>(null);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [cards, setCards] = useState<InstrumentCardSummary[]>([]);
  const [benchmarks, setBenchmarks] = useState<BenchmarkOption[]>([]);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [targets, setTargets] = useState<TargetModel[]>([]);
  const [composition, setComposition] = useState<PortfolioComposition | null>(null);
  const [companiesShown, setCompaniesShown] = useState(COMPANIES_STEP);
  const [couponSuggestions, setCouponSuggestions] = useState<CouponSuggestion[]>([]);
  // Importi netti modificabili dei suggerimenti, indicizzati per card+data.
  // La vista resta nell'URL: ricarica e Indietro conservano il contesto.
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab");
  const tab = TABS.some(item => item.value === requestedTab) ? requestedTab as Tab : "positions";
  function setTab(value: Tab) {
    const next = new URLSearchParams(searchParams); next.set("tab", value); setSearchParams(next);
  }
  // "Tutte" dal dettaglio di una posizione: il registro si apre su quello strumento.
  const [ledgerCard, setLedgerCard] = useState<string | undefined>(undefined);
  const [loading, setLoading] = useState(false);
  const refresh = useRefresh();
  const [priceRefreshTarget, setPriceRefreshTarget] = useState<"history" | "quotes">("history");
  const refreshInFlight = useRef(false);
  // Due stati e non uno: i due pulsanti raccontano due lavori diversi, e un
  // pannello solo mostrerebbe l'esito dell'ultimo al posto di quello che si sta
  // guardando.
  const holdings = useRefresh();
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  // Quale posizione mostra il grafico degli acquisti. Finche' non si sceglie, la
  // piu' grande: e' quella su cui vale di piu' la pena sapere se si e' comprato bene.
  const [pickedChartCard, setPickedChartCard] = useState("");

  const loadSequence = useRef(0);
  const compositionSequence = useRef(0);
  const entry = useTransactionEntry({
    portfolioId, cards, performance, transactions, setTransactions, reload: loadAll,
    showTransactions: () => setTab("transactions"), setError, setMessage,
  });
  const dirty = entry.dirty;
  useHistoryDraft("transaction", dirty, async () => { await loadAll(true); });
  useHistoryRefresh(() => { void loadAll(); void loadCards(); });
  const latestLoad = useRef(loadAll); latestLoad.current = loadAll;
  useEffect(() => {
    const reload = () => void latestLoad.current();
    window.addEventListener(QUOTES_UPDATED, reload);
    return () => window.removeEventListener(QUOTES_UPDATED, reload);
  }, []);

  async function savePortfolioDetails(details: NameAndDescription) {
    if (!portfolioId) return;
    const updated = await updatePortfolio(portfolioId, details);
    setPortfolio(current => current?.id === updated.id ? { ...current, name: updated.name, description: updated.description } : current);
    setMessage("Dettagli del portafoglio aggiornati.");
  }

  // Ricorda la scelta oltre la sessione. Si mandano entrambe le chiavi (una a
  // null) perche' sono alternative: cosi' scegliere una scheda cancella un
  // eventuale portafoglio salvato prima, e "Nessun benchmark" le azzera tutte.
  const saveBenchmark = useCallback(
    (value: string) => {
      if (!portfolioId) return;
      const choice = decodeBenchmark(value);
      void updatePortfolio(portfolioId, {
        benchmark_card_id: choice?.kind === "card" ? choice.id : null,
        benchmark_portfolio_id: choice?.kind === "portfolio" ? choice.id : null
      })
        .then(setPortfolio)
        // Il confronto a schermo funziona lo stesso: qui si e' persa solo la
        // memoria della scelta, e vale la pena dirlo senza rovinare la pagina.
        .catch((currentError) => setError(errorMessage(currentError)));
    },
    [portfolioId]
  );

  // La rata del PAC: si ricorda sul portafoglio, come modello e benchmark.
  const savePacAmount = useCallback(
    (value: number | null) => {
      if (!portfolioId) return;
      void updatePortfolio(portfolioId, { pac_amount: value })
        .then(setPortfolio)
        .catch((currentError) => setError(errorMessage(currentError)));
    },
    [portfolioId]
  );

  // Il modello che il portafoglio insegue: si ricorda, come il benchmark. Sono
  // due cose diverse (uno e' cio' con cui ci si confronta, l'altro cio' che si
  // vorrebbe essere) e vivono in colonne distinte. Il modello e' un target per
  // categorie oppure un modello a strumenti: e' lo stesso della Pianificazione, e lo
  // scostamento lo legge dal portafoglio salvato.
  const saveModel = useCallback(
    (key: string) => {
      if (!portfolioId) return;
      void updatePortfolio(portfolioId, targetSelection(key))
        .then(setPortfolio)
        .catch((currentError) => setError(errorMessage(currentError)));
    },
    [portfolioId]
  );
  const modelOptions = useMemo(() => targetOptions(targets, models), [targets, models]);
  const modelKey = portfolio ? targetKey(portfolio) : "";

  // Un target creato dalla Pianificazione non e' ancora fra le opzioni: si rilegge.
  const followedTarget = portfolio?.target_model_id;
  useEffect(() => {
    if (!followedTarget || targets.some((target) => target.id === followedTarget)) return;
    listTargetModels().then(setTargets).catch((currentError) => setError(errorMessage(currentError)));
  }, [followedTarget]);

  // La chiave del benchmark e' opaca per il pannello ("card:<id>"): la decodifica
  // sta qui, dove si sa che cosa significa.
  const fetchHistory = useCallback(
    (start?: string, benchmark?: string) =>
      getPortfolioHistory(String(portfolioId), start, decodeBenchmark(benchmark)),
    [portfolioId]
  );

  useEffect(() => {
    if (!portfolioId) return;
    void loadAll();
    void loadCards();
  }, [portfolioId]);

  useEffect(() => {
    if (tab === "allocation" && portfolioId && !composition) {
      void loadComposition();
    }
  }, [tab, portfolioId]);

  async function loadAll(throwErrors = false) {
    if (!portfolioId) return;
    const ticket = ++loadSequence.current;
    setLoading(true);
    setError("");
    try {
      const [detail, performancePayload, transactionsPayload, couponsPayload] =
        await Promise.all([
          getPortfolio(portfolioId),
          getPortfolioPerformance(portfolioId),
          listTransactions(portfolioId),
          getCouponSuggestions(portfolioId)
        ]);
      if (ticket !== loadSequence.current) return;
      setPortfolio(detail);
      setPerformance(performancePayload);
      setTransactions(transactionsPayload.results);
      setCouponSuggestions(couponsPayload.results);
      setComposition(null);
      if (tab === "allocation") void loadComposition();
    } catch (currentError) {
      if (ticket === loadSequence.current) setError(errorMessage(currentError));
      if (throwErrors) throw currentError;
    } finally {
      if (ticket === loadSequence.current) setLoading(false);
    }
  }

  async function ignoreCoupon(suggestion: CouponSuggestion) {
    if (!portfolioId) return;
    setLoading(true);
    setError("");
    setMessage("");
    try {
      await dismissCouponSuggestion(portfolioId, {
        card_id: suggestion.card_id,
        coupon_date: suggestion.coupon_date
      });
      setCouponSuggestions((current) =>
        current.filter((item) => couponKey(item) !== couponKey(suggestion))
      );
      setMessage("Cedola ignorata: non verrà più proposta.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  async function loadCards() {
    try {
      const [payload, portfolios, targetModels] = await Promise.all([
        listInstrumentCards({ status: "active", limit: 200 }),
        listPortfolios(),
        listTargetModels()
      ]);
      setTargets(targetModels);
      setCards(payload.results.filter((card) => card.instrument_type !== "index"));
      setBenchmarks(buildBenchmarkOptions(payload.results, portfolios.results));
      setModels(followableModels(portfolios.results));
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  async function loadComposition() {
    if (!portfolioId) return;
    const ticket = ++compositionSequence.current;
    setLoading(true);
    try {
      const result = await getPortfolioComposition(portfolioId);
      if (ticket !== compositionSequence.current) return;
      setComposition(result);
      setCompaniesShown(COMPANIES_STEP);
    } catch (currentError) {
      if (ticket === compositionSequence.current) setError(errorMessage(currentError));
    } finally {
      if (ticket === compositionSequence.current) setLoading(false);
    }
  }

  const chartCardId = useMemo(() => chartCard(performance?.positions ?? [], pickedChartCard), [performance, pickedChartCard]);

  async function removeTransaction(transaction: Transaction) {
    if (!portfolioId) return;
    const confirmed = await confirm({
      title: "Elimina operazione",
      message: `Vuoi eliminare ${transactionTypeLabel(transaction.type).toLowerCase()} su ${transaction.card_name ?? transaction.card_id
        } del ${formatDate(transaction.trade_date)}?`,
      confirmLabel: "Elimina",
      danger: true
    });
    if (!confirmed) return;
    setLoading(true);
    setError("");
    setMessage("");
    try {
      await deleteTransaction(portfolioId, transaction.id);

      await loadAll();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  /** Ogni comando richiede una sola famiglia di dati. I prezzi includono
   *  anche i cambi necessari a valorizzare gli strumenti in euro. */
  async function refreshPortfolio(target: "history" | "quotes" | "holdings", force = false) {
    if (!portfolioId || refreshInFlight.current) return;
    refreshInFlight.current = true;
    setError("");
    setMessage("");
    try {
      if (target === "holdings") {
        await holdings.run({ portfolio_ids: [portfolioId] }, { targets: ["holdings"], force });
      } else {
        setPriceRefreshTarget(target);
        await refresh.run({ portfolio_ids: [portfolioId] }, { targets: [target, "fx"], force });
      }
      await loadAll();
    } finally {
      refreshInFlight.current = false;
    }
  }

  async function refreshPrices(target: "history" | "quotes", force = false) {
    await refreshPortfolio(target, force);
  }

  /** Il sottostante dei fondi: un pulsante suo, e uno stato suo.
   *
   *  Sta separato dai prezzi perche' cambia una volta al mese mentre i prezzi
   *  cambiano ogni giorno: legarli vorrebbe dire riscaricare millecinquecento
   *  righe di composizione a ogni aggiornamento di prezzi, per scoprire che sono
   *  le stesse. */
  async function refreshHoldings(force = false) {
    await refreshPortfolio("holdings", force);
  }

  return {
    portfolio,
    savePortfolioDetails,
    performance,
    error,
    refreshPrices,
    priceRefreshTarget,
    loading,
    refresh,
    holdings,
    refreshHoldings,
    tab,
    setTab,
    couponSuggestions,
    message,
    portfolioId,
    benchmarks,
    fetchHistory,
    saveBenchmark,
    models,
    modelOptions,
    modelKey,
    saveModel,
    setPortfolio,
    savePacAmount,
    ledgerCard,
    setLedgerCard,
    chartCardId,
    setPickedChartCard,
    ignoreCoupon,
    ...entry,
    transactions,
    canDelete,
    removeTransaction,
    composition,
    companiesShown,
    setCompaniesShown
  };
}
