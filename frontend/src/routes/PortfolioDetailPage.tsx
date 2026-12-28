import { useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";

import { deletePortfolio } from "../api/portfolios";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import { RefreshPanel } from "../components/RefreshPanel";
import type { MenuItem } from "../components/ui/Menu";
import { errorMessage, plural } from "../lib/format";
import { previewNumber, readTargetAmount, resolveModelAllocation } from "../lib/modelAllocation";
import { duplicateModelById } from "./models/actions";
import CategoryTree from "./models/CategoryTree";
import InstrumentsTable, { flatWeights } from "./models/InstrumentsTable";
import ModelHead, { MODEL_TABS, type ModelTab } from "./models/ModelHead";
import { categoryColor, categoryLabel } from "./models/model";
import SettingsTab from "./models/SettingsTab";
import { useModelDraft } from "./models/useModelDraft";
import { BacktestCard, shortWeight, WeightsCard, type WeightPart } from "./models/WeightsCards";
import PortfolioAllocation from "./real-portfolio/PortfolioAllocation";
import { COMPANIES_STEP } from "./real-portfolio/model";

/** Le tinte di una categoria per i suoi strumenti: il primo pieno, poi più chiari. */
const shade = (color: string, index: number) => index ? `color-mix(in srgb, ${color} ${Math.max(100 - index * 28, 30)}%, white)` : color;

/**
 * Un modello per l'analisi (portafoglio modello o benchmark personale): testata
 * come il portafoglio e tre schede, Allocazione · Composizione · Impostazioni.
 * Le modifiche delle schede sono una bozza sola, con la barra in basso.
 */
export default function PortfolioDetailPage() {
  const { portfolioId } = useParams();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [params, setParams] = useSearchParams();
  const draft = useModelDraft(portfolioId);
  const [companiesShown, setCompaniesShown] = useState(COMPANIES_STEP);
  const requested = params.get("tab") as ModelTab | null;
  const tab: ModelTab = MODEL_TABS.some((item) => item.value === requested) ? requested! : "allocation";
  const { portfolio } = draft;

  function chooseTab(next: ModelTab) {
    const search = new URLSearchParams(params);
    if (next === "allocation") search.delete("tab"); else search.set("tab", next);
    setParams(search, { replace: true });
  }

  if (!portfolio) {
    return <main className="workspace-page">
      {draft.error ? <div className="error-banner">{draft.error}</div> : <PageSkeleton tiles={2} rows={6} />}
    </main>;
  }

  const byCategories = portfolio.construction_mode === "categories";
  const byShares = !byCategories && portfolio.kind !== "benchmark" && draft.allocationMode === "shares";
  const cardById = new Map(draft.cards.map((card) => [card.id, card]));
  const amount = (() => { try { return readTargetAmount(draft.targetAmount); } catch { return null; } })();
  const prices = new Map((draft.composition?.positions ?? []).map((position) => [position.card_id,
    position.market_value != null && position.shares ? position.market_value / position.shares : null]));
  const assignments = { ...(draft.organization?.default_assignments ?? {}), ...(draft.organization?.assignments ?? {}) };
  const categoryOf = (cardId: string) => assignments[cardId] ?? cardById.get(cardId)?.default_category ?? "unclassified";

  // I pesi della bozza, per le barre della card "Pesi".
  let instrumentParts: WeightPart[];
  let categoryParts: WeightPart[];
  let weightsAside: string;
  let complete = true;
  if (byCategories) {
    const allocation = resolveModelAllocation(draft.categories, draft.positions);
    complete = allocation.complete;
    const roots = draft.categories.filter((category) => category.parent_id === null && category.enabled !== false);
    categoryParts = roots.filter((category) => (allocation.categoryWeights[category.id] ?? 0) > 0).map((category) => ({
      key: category.id, label: category.name, value: allocation.categoryWeights[category.id], color: categoryColor(category.id)
    }));
    const seen = new Map<string, number>();
    instrumentParts = draft.positions.filter((position) => position.enabled && (allocation.weights[position.card_id] ?? 0) > 0)
      .sort((left, right) => (allocation.weights[right.card_id] ?? 0) - (allocation.weights[left.card_id] ?? 0))
      .map((position) => {
        const index = seen.get(position.category_id ?? "") ?? 0;
        seen.set(position.category_id ?? "", index + 1);
        return {
          key: position.card_id, label: position.canonical_symbol || position.card_name,
          detail: position.canonical_symbol ? position.card_name : undefined,
          value: allocation.weights[position.card_id], color: categoryColor(position.category_id ?? "")
        };
      });
    weightsAside = `somma delle categorie inserita ${shortWeight(allocation.categoryInputTotal)}`;
  } else {
    const weights = flatWeights(draft.positions, byShares, prices);
    const seen = new Map<string, number>();
    const sums = new Map<string, number>();
    instrumentParts = draft.positions.filter((position) => position.enabled && weights.share(position.card_id) > 0).map((position) => {
      const category = categoryOf(position.card_id);
      const index = seen.get(category) ?? 0;
      seen.set(category, index + 1);
      sums.set(category, (sums.get(category) ?? 0) + weights.share(position.card_id));
      return { key: position.card_id, label: position.canonical_symbol || position.card_name, value: weights.share(position.card_id), color: shade(categoryColor(category), index) };
    });
    categoryParts = [...sums.entries()].map(([key, value]) => ({ key, label: categoryLabel(key), value, color: categoryColor(key) }));
    const active = draft.positions.filter((position) => position.enabled).length;
    weightsAside = `${plural(active, "strumento attivo", "strumenti attivi")} su ${draft.positions.length}`;
    complete = weights.total > 0 && draft.positions.some((position) => position.enabled && (byShares ? previewNumber(position.shares) : previewNumber(position.weight_pct)) > 0);
  }
  const savedComplete = byCategories ? portfolio.allocation_complete !== false : portfolio.positions.some((position) => position.enabled !== false);

  async function remove() {
    const ok = await confirm({ title: "Elimina modello", message: `Vuoi eliminare definitivamente "${portfolio!.name}"?`, confirmLabel: "Elimina", danger: true });
    if (!ok) return;
    try {
      await deletePortfolio(portfolio!.id);
      navigate("/models");
    } catch (currentError) {
      draft.setError(errorMessage(currentError));
    }
  }

  async function duplicate() {
    try {
      const copy = await duplicateModelById(portfolio!.id);
      navigate(`/models/${copy.id}`);
    } catch (currentError) {
      draft.setError(errorMessage(currentError));
    }
  }

  const menu: MenuItem[] = [
    { label: "Analisi fattoriale", icon: "chart", to: `/analysis/factor-models?portfolio=${encodeURIComponent(portfolio.id)}&perspective=model`, disabled: !savedComplete },
    { label: "Duplica", onSelect: () => void duplicate() },
    ...(canDelete ? [{ label: "Elimina modello", icon: "x" as const, danger: true, separated: true, onSelect: () => void remove() }] : []),
  ];
  const running = draft.refresh.running;

  return <main className="workspace-page">
    <section className="page-section model-page">
      <ModelHead portfolio={portfolio} usage={draft.usage} tab={tab} onTab={chooseTab} complete={savedComplete}
        busy={running || draft.saving} refreshLabel={running ? "Aggiornamento…" : null}
        onRefresh={(kind, force) => void draft.runRefresh(kind, force)} menu={menu} />
      {draft.error ? <div className="error-banner">{draft.error}</div> : null}
      {draft.message ? <div className="status-banner" role="status">{draft.message}</div> : null}
      <RefreshPanel state={draft.refresh} variant={draft.refreshKind === "holdings" ? "holdings" : "prices"}
        onForce={() => void draft.runRefresh(draft.refreshKind, true)} />

      {tab === "allocation" ? <>
        <div className="grid-2 model-top">
          <WeightsCard aside={weightsAside} instruments={instrumentParts} categories={categoryParts} byCategories={byCategories} />
          <BacktestCard backtest={draft.backtest} error={draft.backtestError} dirty={draft.dirty} modelId={portfolio.id} />
        </div>
        {byCategories
          ? <CategoryTree draft={draft} cardById={cardById} amount={amount} />
          : <InstrumentsTable draft={draft} cardById={cardById} categoryOf={categoryOf} prices={prices} amount={amount} />}
      </> : null}

      {tab === "composition" ? (draft.composition
        ? <PortfolioAllocation composition={draft.composition} companiesShown={companiesShown} setCompaniesShown={setCompaniesShown} />
        : <p className="empty-state" role="status">{draft.compositionError
          || (byCategories && portfolio.allocation_complete === false ? "Completa le categorie e salva il modello per calcolarne la composizione."
            : !savedComplete ? "Aggiungi almeno uno strumento attivo e salva il modello." : "Caricamento composizione…")}</p>) : null}

      {tab === "settings" ? <SettingsTab draft={draft} canDelete={canDelete} onDelete={() => void remove()} /> : null}

      {draft.dirty ? <div className="draft-bar" role="region" aria-label="Modifiche non salvate">
        <span>Modifiche non salvate al modello{!complete ? " · incompleto: si salva comunque" : ""}</span>
        <div className="draft-bar-actions">
          <button type="button" className="button" disabled={draft.saving} onClick={draft.discard}>Scarta</button>
          <button type="button" className="button button-primary" disabled={draft.saving || draft.history.busy || draft.history.stale}
            onClick={() => void draft.save()}>Salva modello</button>
        </div>
      </div> : null}
    </section>
  </main>;
}
