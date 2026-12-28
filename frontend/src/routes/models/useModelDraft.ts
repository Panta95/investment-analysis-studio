import { useEffect, useRef, useState } from "react";

import { listAllInstrumentCards } from "../../api/instruments";
import { getOrganization, saveOrganization } from "../../api/organization";
import { getModelBacktest, getModelUsage, getPortfolio, getPortfolioComposition, updatePortfolio } from "../../api/portfolios";
import { useHistory, useHistoryDraft, useHistoryRefresh } from "../../history/HistoryProvider";
import { useRefresh } from "../../hooks/useRefresh";
import { errorMessage } from "../../lib/format";
import { readModelNumber, readTargetAmount, type ModelCategoryDraft, type ModelPositionDraft } from "../../lib/modelAllocation";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { PortfolioOrganization } from "../../types/organization";
import type {
  ModelBacktest, ModelSort, ModelUsage, PortfolioAllocationMode, PortfolioComposition, PortfolioDetail, PortfolioPosition,
  PortfolioRebalancing
} from "../../types/portfolio";

const text = (value: number | null | undefined) => value == null ? "" : String(value).replace(".", ",");

function positionDraft(position: PortfolioPosition): ModelPositionDraft {
  return {
    card_id: position.card_id,
    card_name: position.card_name ?? "Scheda strumento",
    isin: position.isin ?? "",
    canonical_symbol: position.canonical_symbol ?? "",
    has_snapshot: Boolean(position.selected_snapshot_id),
    shares: text(position.shares),
    weight_pct: text(position.weight_pct),
    category_id: position.category_id ?? null,
    relative_weight_pct: text(position.relative_weight_pct),
    weight_basis: position.absolute_weight_pct == null ? "relative" : "absolute",
    absolute_weight_pct: text(position.absolute_weight_pct),
    sort_order: position.sort_order ?? 0,
    enabled: position.enabled !== false
  };
}

const categoryDrafts = (detail: PortfolioDetail): ModelCategoryDraft[] =>
  (detail.categories ?? []).map((category) => ({ ...category, weight_pct: text(category.weight_pct) }));

export type RefreshKind = "history" | "quotes" | "holdings";

/**
 * Il modello e la sua bozza: tutto ciò che le tre schede modificano (pesi,
 * strumenti, categorie, nome, ribilanciamento, cifra target) resta in una bozza
 * sola, salvata o scartata dalla barra in basso. Composizione, come sarebbe
 * andato e usi si rileggono dopo ogni salvataggio.
 */
export function useModelDraft(portfolioId: string | undefined) {
  const history = useHistory();
  const refresh = useRefresh();
  const [portfolio, setPortfolio] = useState<PortfolioDetail | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [allocationMode, setAllocationMode] = useState<PortfolioAllocationMode>("weight");
  const [rebalancing, setRebalancing] = useState<PortfolioRebalancing>("daily");
  const [targetAmount, setTargetAmount] = useState("");
  const [categories, setCategories] = useState<ModelCategoryDraft[]>([]);
  const [categorySort, setCategorySort] = useState<ModelSort>("manual");
  const [positionSort, setPositionSort] = useState<ModelSort>("manual");
  const [positions, setPositions] = useState<ModelPositionDraft[]>([]);
  const [cards, setCards] = useState<InstrumentCardSummary[]>([]);
  const [composition, setComposition] = useState<PortfolioComposition | null>(null);
  const [compositionError, setCompositionError] = useState("");
  const [organization, setOrganization] = useState<PortfolioOrganization | null>(null);
  const [usage, setUsage] = useState<ModelUsage | null>(null);
  const [backtest, setBacktest] = useState<ModelBacktest | null>(null);
  const [backtestError, setBacktestError] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [refreshKind, setRefreshKind] = useState<RefreshKind>("history");
  const sequence = useRef(0);
  const derivedSequence = useRef(0);

  const snapshot = (p: { shares: string; weight_pct: string; enabled: boolean; category_id: string | null; weight_basis: string; absolute_weight_pct: string; relative_weight_pct: string; sort_order: number; card_id: string }) =>
    [p.card_id, p.shares, p.weight_pct, p.enabled, p.category_id, p.weight_basis, p.weight_basis === "absolute" ? p.absolute_weight_pct : p.relative_weight_pct, p.sort_order];
  const dirty = Boolean(portfolio && (
    name !== portfolio.name
    || description !== (portfolio.description ?? "")
    || targetAmount !== text(portfolio.target_amount)
    || allocationMode !== portfolio.allocation_mode
    || rebalancing !== portfolio.rebalancing
    || categorySort !== (portfolio.category_sort ?? "manual")
    || positionSort !== (portfolio.position_sort ?? "manual")
    || JSON.stringify(positions.map(snapshot)) !== JSON.stringify(portfolio.positions.map(positionDraft).map(snapshot))
    || JSON.stringify(categories) !== JSON.stringify(categoryDrafts(portfolio))
  ));
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  // Rileggere con una bozza aperta aggiorna il modello salvato e lascia la bozza.
  useHistoryDraft("model", dirty, async () => {
    if (portfolioId) await load(portfolioId, true);
  });
  useHistoryRefresh(() => { if (portfolioId) void load(portfolioId, true); });
  useEffect(() => { if (portfolioId) void load(portfolioId); }, [portfolioId]);

  function apply(detail: PortfolioDetail) {
    setPortfolio(detail);
    setName(detail.name);
    setDescription(detail.description ?? "");
    setAllocationMode(detail.allocation_mode);
    setRebalancing(detail.rebalancing ?? "daily");
    setTargetAmount(text(detail.target_amount));
    setCategories(categoryDrafts(detail));
    setCategorySort(detail.category_sort ?? "manual");
    setPositionSort(detail.position_sort ?? "manual");
    setPositions(detail.positions.map(positionDraft));
  }

  async function load(id: string, preserveDraft = false) {
    const ticket = ++sequence.current;
    try {
      const [detail, list] = await Promise.all([getPortfolio(id), listAllInstrumentCards()]);
      if (ticket !== sequence.current) return;
      if (preserveDraft && dirtyRef.current) setPortfolio(detail); else apply(detail);
      setCards(list.filter((card) => card.status !== "archived"));
      setError("");
      void loadDerived(detail);
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }

  /** Ciò che dipende dal modello salvato: composizione, categorie degli
   *  strumenti, usi e come sarebbe andato. */
  async function loadDerived(detail: PortfolioDetail) {
    const ticket = ++derivedSequence.current;
    const incomplete = detail.construction_mode === "categories" && detail.allocation_complete === false;
    const empty = !detail.positions.some((position) => position.enabled !== false);
    const [compositionResult, organizationResult, usageResult, backtestResult] = await Promise.allSettled([
      incomplete || empty ? Promise.resolve(null) : getPortfolioComposition(detail.id),
      detail.construction_mode === "categories" ? Promise.resolve(null) : getOrganization(detail.id),
      getModelUsage(detail.id),
      incomplete || empty ? Promise.resolve(null) : getModelBacktest(detail.id, 5),
    ]);
    if (ticket !== derivedSequence.current) return;
    setComposition(compositionResult.status === "fulfilled" ? compositionResult.value : null);
    setCompositionError(compositionResult.status === "rejected" ? errorMessage(compositionResult.reason) : "");
    setOrganization(organizationResult.status === "fulfilled" ? organizationResult.value : null);
    setUsage(usageResult.status === "fulfilled" ? usageResult.value : null);
    setBacktest(backtestResult.status === "fulfilled" ? backtestResult.value : null);
    setBacktestError(backtestResult.status === "rejected" ? errorMessage(backtestResult.reason)
      : incomplete ? "Il modello è incompleto: completa le categorie per ricostruirlo."
        : empty ? "Aggiungi almeno uno strumento attivo per ricostruirlo." : "");
  }

  function discard() {
    if (portfolio) apply(portfolio);
    setMessage("");
    setError("");
  }

  async function save() {
    if (!portfolio || history.busy || history.stale) return;
    if (!name.trim()) {
      setError("Inserisci un nome per il modello.");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      const categoriesMode = portfolio.construction_mode === "categories";
      const updated = await updatePortfolio(portfolio.id, {
        name: name.trim(),
        description: description.trim() || null,
        allocation_mode: allocationMode,
        category_sort: categorySort,
        position_sort: positionSort,
        categories: categories.map((category) => ({ ...category, weight_pct: readModelNumber(category.weight_pct, `Peso ${category.name}`) ?? 0 })),
        rebalancing,
        target_amount: readTargetAmount(targetAmount),
        positions: positions.map((position) => ({
          card_id: position.card_id,
          shares: readModelNumber(position.shares, `Quote ${position.card_name}`, false),
          weight_pct: categoriesMode ? null : readModelNumber(position.weight_pct, `Peso ${position.card_name}`),
          category_id: position.category_id,
          relative_weight_pct: position.weight_basis === "absolute" ? null : readModelNumber(position.relative_weight_pct, `Peso relativo ${position.card_name}`),
          absolute_weight_pct: position.weight_basis === "absolute" ? readModelNumber(position.absolute_weight_pct, `Peso assoluto ${position.card_name}`) : null,
          sort_order: position.sort_order,
          enabled: position.enabled
        }))
      });
      apply(updated);
      setMessage("Modello salvato.");
      void loadDerived(updated);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  /** Prezzi (storici o di oggi) e cambi, oppure i sottostanti dei fondi. */
  async function runRefresh(kind: RefreshKind, force = false) {
    if (!portfolio) return;
    setError("");
    setMessage("");
    setRefreshKind(kind);
    await refresh.run({ portfolio_ids: [portfolio.id] }, { targets: kind === "holdings" ? ["holdings"] : [kind, "fx"], force });
    void loadDerived(portfolio);
  }

  function addPosition(card: InstrumentCardSummary, categoryId: string | null = null) {
    setPositions((current) => current.some((position) => position.card_id === card.id) ? current : [...current, {
      card_id: card.id,
      card_name: card.name ?? "Scheda strumento",
      isin: card.isin ?? "",
      canonical_symbol: card.canonical_symbol ?? "",
      has_snapshot: Boolean(card.selected_snapshot_id),
      shares: "",
      weight_pct: "",
      enabled: true,
      category_id: categoryId,
      relative_weight_pct: "",
      weight_basis: "relative",
      absolute_weight_pct: "",
      sort_order: Math.max(-1, ...current.filter((position) => position.category_id === categoryId).map((position) => position.sort_order)) + 1
    }]);
  }

  /** La categoria di uno strumento in un modello per strumenti: sta
   *  nell'organizzazione del modello, non nella bozza, e si salva subito. */
  async function assignCategory(cardId: string, category: string) {
    if (!portfolio || !organization) return;
    setError("");
    try {
      const assignments = { ...organization.assignments, [cardId]: category } as PortfolioOrganization["assignments"];
      const saved = await saveOrganization(portfolio.id, {
        assignments, group_order: organization.group_order,
        category_sort: organization.category_sort, position_sort: organization.position_sort,
      }, organization.revision);
      setOrganization(saved);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  const patchPosition = (cardId: string, patch: Partial<ModelPositionDraft>) =>
    setPositions((current) => current.map((position) => position.card_id === cardId ? { ...position, ...patch } : position));
  const removePosition = (cardId: string) =>
    setPositions((current) => current.filter((position) => position.card_id !== cardId));

  return {
    portfolio, cards, composition, compositionError, organization, usage, backtest, backtestError,
    name, setName, description, setDescription, allocationMode, setAllocationMode, rebalancing, setRebalancing,
    targetAmount, setTargetAmount, categories, setCategories, categorySort, setCategorySort, positionSort, setPositionSort,
    positions, setPositions, addPosition, patchPosition, removePosition, assignCategory,
    dirty, saving, error, setError, message, setMessage, save, discard, history,
    refresh, refreshKind, runRefresh,
  };
}

export type ModelDraft = ReturnType<typeof useModelDraft>;
