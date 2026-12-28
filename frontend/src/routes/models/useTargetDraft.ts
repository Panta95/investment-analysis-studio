import { useEffect, useRef, useState } from "react";

import { listAccounts } from "../../api/accounts";
import { ApiError } from "../../api/http";
import { listEquivalentGroups } from "../../api/equivalents";
import { listAllInstrumentCards } from "../../api/instruments";
import { listPortfolios, updatePortfolio } from "../../api/portfolios";
import { createTargetModel, getTargetComparison, getTargetModel, updateTargetModel } from "../../api/targetModels";
import { portfolioColor } from "../../components/WealthView";
import { useHistory, useHistoryDraft, useHistoryRefresh } from "../../history/HistoryProvider";
import { errorMessage } from "../../lib/format";
import { readTargetAmount } from "../../lib/modelAllocation";
import { PORTFOLIO_CATEGORIES } from "../../lib/organization";
import { categoryDraft, draftNumber, emptyCategory, instrumentDraft, targetPayload, type CategoryDraft, type InstrumentDraft } from "../../lib/targetModels";
import { targetSelection } from "../../lib/targetOptions";
import type { EquivalentGroup } from "../../types/equivalents";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { TargetCategory, TargetComparison, TargetInstrument, TargetMeasure, TargetModel } from "../../types/targetModels";

/** Da dove parte un obiettivo nuovo: lo prepara il pannello "Nuovo obiettivo". */
export interface TargetStart {
  name: string;
  description: string;
  measure: TargetMeasure;
  categories?: TargetCategory[];
  leveraged?: TargetInstrument[];
  target_amount?: number | null;
  /** I nomi delle voci, se vengono dalle posizioni di un portafoglio. */
  names?: Record<string, string>;
  /** Il portafoglio di cui si guarda la posizione; con `link` lo si collega alla creazione. */
  source?: { id: string; name: string };
  link?: boolean;
  /** Una riga che dice da dove si è partiti. */
  origin?: string;
}

/** Un portafoglio di cui la pagina mostra la posizione rispetto all'obiettivo. */
export interface WatchedPortfolio {
  id: string;
  name: string;
  color: string;
  accountName: string | null;
  comparison: TargetComparison | null;
  error: string;
}

const amountText = (value: number | null | undefined) => value == null ? "" : String(value).replace(".", ",");

/** Tutte le categorie del catalogo, nel suo ordine: quelle assenti hanno peso zero. */
function allCategories(saved: TargetCategory[] = []): CategoryDraft[] {
  const byId = new Map(saved.map((category) => [category.category_id, categoryDraft(category)]));
  return PORTFOLIO_CATEGORIES.map((category) => byId.get(category.id) ?? emptyCategory(category.id));
}

const visible = (categories: CategoryDraft[]) =>
  categories.filter((category) => draftNumber(category.weight) > 0 || category.instruments.length).map((category) => category.category_id);

interface Snapshot { name: string; description: string; measure: TargetMeasure; amount: string; categories: CategoryDraft[]; leveraged: InstrumentDraft[] }
const fingerprint = (value: Snapshot) => JSON.stringify(value);

/**
 * L'obiettivo e la sua bozza: nome, descrizione, misura, cifra target, pesi e
 * bande di categorie e voci, quota a leva. Un obiettivo nuovo è una bozza che
 * non esiste ancora: la si crea dalla barra in basso. Accanto, la posizione di
 * oggi dei portafogli collegati (o di quello da cui si parte).
 */
export function useTargetDraft(targetId: string | undefined, start: TargetStart | null) {
  const history = useHistory();
  const creating = targetId === "new";
  const [target, setTarget] = useState<TargetModel | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [measure, setMeasure] = useState<TargetMeasure>("capital");
  const [amount, setAmount] = useState("");
  const [categories, setCategories] = useState<CategoryDraft[]>(allCategories());
  const [leveraged, setLeveraged] = useState<InstrumentDraft[]>([]);
  const [shown, setShown] = useState<string[]>([]);
  const [saved, setSaved] = useState("");
  const [cards, setCards] = useState<InstrumentCardSummary[]>([]);
  const [groups, setGroups] = useState<EquivalentGroup[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [watched, setWatched] = useState<WatchedPortfolio[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [message, setMessage] = useState("");
  const sequence = useRef(0);
  const watchSequence = useRef(0);

  const current: Snapshot = { name, description, measure, amount, categories, leveraged };
  const dirty = creating || (target != null && fingerprint(current) !== saved);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  useHistoryDraft(`target-model-${targetId ?? "new"}`, dirty && !creating, async () => {
    if (targetId && !creating) await load(targetId, true);
  });
  useHistoryRefresh(() => { if (targetId && !creating) void load(targetId, true); });

  useEffect(() => {
    setLoaded(false);
    setError("");
    setConflict(false);
    void loadCatalog();
    if (creating) {
      applyValues({
        name: start?.name ?? "", description: start?.description ?? "", measure: start?.measure ?? "capital",
        categories: start?.categories ?? [], leveraged: start?.leveraged ?? [], target_amount: start?.target_amount ?? null,
      });
      setTarget(null);
      setNames(start?.names ?? {});
      setLoaded(true);
      void watch(start?.source ? [start.source] : []);
    } else if (targetId) {
      void load(targetId);
    }
  }, [targetId]);

  function applyValues(values: { name: string; description: string | null; measure?: TargetMeasure; categories: TargetCategory[]; leveraged?: TargetInstrument[]; target_amount?: number | null }) {
    const next: Snapshot = {
      name: values.name,
      description: values.description ?? "",
      measure: values.measure ?? "capital",
      amount: amountText(values.target_amount),
      categories: allCategories(values.categories),
      leveraged: (values.leveraged ?? []).map(instrumentDraft),
    };
    setName(next.name);
    setDescription(next.description);
    setMeasure(next.measure);
    setAmount(next.amount);
    setCategories(next.categories);
    setLeveraged(next.leveraged);
    setShown(visible(next.categories));
    setSaved(fingerprint(next));
  }

  async function loadCatalog() {
    try {
      const [list, equivalents] = await Promise.all([listAllInstrumentCards(), listEquivalentGroups()]);
      setCards(list.filter((card) => card.status !== "archived" && card.instrument_type !== "index"));
      setGroups(equivalents);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  async function load(id: string, preserveDraft = false) {
    const ticket = ++sequence.current;
    try {
      const model = await getTargetModel(id);
      if (ticket !== sequence.current) return;
      setTarget(model);
      setNames((known) => ({ ...known, ...model.instrument_names }));
      if (!(preserveDraft && dirtyRef.current)) applyValues(model);
      else setSaved(fingerprint({
        name: model.name, description: model.description ?? "", measure: model.measure ?? "capital", amount: amountText(model.target_amount),
        categories: allCategories(model.categories), leveraged: (model.leveraged ?? []).map(instrumentDraft),
      }));
      setLoaded(true);
      setError("");
      void watch(model.linked_portfolios);
    } catch (currentError) {
      if (ticket === sequence.current) {
        setError(errorMessage(currentError));
        setLoaded(true);
      }
    }
  }

  /** La posizione di oggi dei portafogli: valore, peso di ogni categoria, stato. */
  async function watch(portfolios: { id: string; name: string }[]) {
    const ticket = ++watchSequence.current;
    if (!portfolios.length) {
      setWatched([]);
      return;
    }
    const [real, accounts] = await Promise.all([
      listPortfolios("real").then((response) => response.results).catch(() => []),
      listAccounts().then((response) => response.results).catch(() => []),
    ]);
    const results = await Promise.allSettled(portfolios.map((portfolio) => getTargetComparison(portfolio.id)));
    if (ticket !== watchSequence.current) return;
    const accountNames = new Map(accounts.map((account) => [account.id, account.name]));
    setWatched(portfolios.map((portfolio, index) => {
      const order = real.findIndex((item) => item.id === portfolio.id);
      const summary = real[order];
      const result = results[index];
      return {
        id: portfolio.id,
        name: portfolio.name,
        color: order >= 0 ? portfolioColor(order) : "var(--muted)",
        accountName: summary?.account_id ? accountNames.get(summary.account_id) ?? null : null,
        comparison: result.status === "fulfilled" ? result.value : null,
        error: result.status === "rejected" ? errorMessage(result.reason) : "",
      };
    }));
  }

  function discard() {
    if (target) applyValues(target);
    setError("");
    setMessage("");
  }

  /** Salva l'obiettivo; uno nuovo si crea e, se si parte da un portafoglio, gli si collega. */
  async function save(): Promise<TargetModel | null> {
    if (saving || history.busy || history.stale) return null;
    setError("");
    setMessage("");
    let values;
    try {
      values = targetPayload(name, description, categories, measure, leveraged, readTargetAmount(amount));
    } catch (currentError) {
      setError(errorMessage(currentError));
      return null;
    }
    setSaving(true);
    try {
      const result = target ? await updateTargetModel(target.id, values, target.revision) : await createTargetModel(values);
      if (!target && start?.link && start.source) await updatePortfolio(start.source.id, targetSelection(`categories:${result.id}`));
      if (target) {
        setTarget(result);
        applyValues(result);
        setMessage("Obiettivo salvato.");
        void watch(result.linked_portfolios);
      }
      return result;
    } catch (currentError) {
      setError(errorMessage(currentError));
      setConflict(currentError instanceof ApiError && currentError.status === 409);
      return null;
    } finally {
      setSaving(false);
    }
  }

  /** Dopo un conflitto: rilegge l'obiettivo salvato e scarta la bozza. */
  async function reload() {
    if (!target) return;
    setConflict(false);
    setError("");
    const ticket = ++sequence.current;
    try {
      const model = await getTargetModel(target.id);
      if (ticket !== sequence.current) return;
      setTarget(model);
      applyValues(model);
      void watch(model.linked_portfolios);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  const patchCategory = (id: string, patch: Partial<CategoryDraft>) =>
    setCategories((list) => list.map((category) => category.category_id === id ? { ...category, ...patch } : category));

  function addCategory(id: string) {
    if (!shown.includes(id)) setShown((list) => PORTFOLIO_CATEGORIES.map((category) => category.id).filter((item) => item === id || list.includes(item)));
  }

  function removeCategory(id: string) {
    patchCategory(id, { weight: "0", band: "", relBand: "", instruments: [] });
    setShown((list) => list.filter((item) => item !== id));
  }

  /** Una voce nuova riempie ciò che resta libero della categoria. */
  function addItem(categoryId: string, cardId: string) {
    setCategories((list) => list.map((category) => {
      if (category.category_id !== categoryId || category.instruments.some((item) => item.card_id === cardId)) return category;
      const used = category.instruments.reduce((sum, item) => sum + draftNumber(item.weight), 0);
      const free = Math.max(0, Math.round((100 - used) * 100) / 100);
      return { ...category, instruments: [...category.instruments, { card_id: cardId, weight: String(free).replace(".", ","), band: "", relBand: "" }] };
    }));
  }

  const patchItem = (categoryId: string, cardId: string, patch: Partial<InstrumentDraft>) =>
    setCategories((list) => list.map((category) => category.category_id !== categoryId ? category : {
      ...category, instruments: category.instruments.map((item) => item.card_id === cardId ? { ...item, ...patch } : item),
    }));

  const removeItem = (categoryId: string, cardId: string) =>
    setCategories((list) => list.map((category) => category.category_id !== categoryId ? category : {
      ...category, instruments: category.instruments.filter((item) => item.card_id !== cardId),
    }));

  function addLeveraged(cardId: string) {
    setLeveraged((list) => {
      if (list.some((item) => item.card_id === cardId)) return list;
      const used = list.reduce((sum, item) => sum + draftNumber(item.weight), 0);
      return [...list, { card_id: cardId, weight: String(Math.max(0, Math.round((100 - used) * 100) / 100)).replace(".", ","), band: "", relBand: "" }];
    });
  }
  const patchLeveraged = (cardId: string, patch: Partial<InstrumentDraft>) =>
    setLeveraged((list) => list.map((item) => item.card_id === cardId ? { ...item, ...patch } : item));
  const removeLeveraged = (cardId: string) => setLeveraged((list) => list.filter((item) => item.card_id !== cardId));

  return {
    creating, target, loaded, cards, groups, names, watched,
    name, setName, description, setDescription, measure, setMeasure, amount, setAmount,
    categories, shown, patchCategory, addCategory, removeCategory, addItem, patchItem, removeItem,
    leveraged, addLeveraged, patchLeveraged, removeLeveraged,
    dirty, saving, error, setError, conflict, message, setMessage, save, discard, reload, history,
  };
}

export type TargetDraft = ReturnType<typeof useTargetDraft>;
