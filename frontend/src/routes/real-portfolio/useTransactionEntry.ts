import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { ApiError } from "../../api/http";
import { createTransaction, getAccruedInterestPreview, updateTransaction } from "../../api/transactions";
import { useConfirm } from "../../components/ConfirmDialog";
import { useHistory } from "../../history/HistoryProvider";
import { todayIsoDate } from "../../lib/dates";
import { errorMessage } from "../../lib/format";
import { TRANSACTION_TYPE_LABELS, transactionTypeLabel } from "../../lib/labels";
import {
  continuedTransactionForm,
  emptyTransactionForm,
  parseDecimal,
  similarTransactions,
  transactionCashAmount,
  transactionPayload,
  validateTransactionForm,
  type TransactionFieldErrors,
  type TransactionFormState
} from "../../lib/transactionEntry";
import type { InstrumentCardSummary } from "../../types/instrument";
import type {
  AccruedInterestPreview,
  PlannedTrade,
  PortfolioPerformance,
  Transaction,
  TransactionType
} from "../../types/wealth";
import {
  apiFieldErrors,
  entrySummary,
  entryTerms,
  entryUnitPrice,
  formFromPlan,
  formFromTransaction,
  instrumentChoices,
  patchedForm
} from "./model";

interface TransactionEntryOptions {
  portfolioId: string | undefined;
  cards: InstrumentCardSummary[];
  performance: PortfolioPerformance | null;
  transactions: Transaction[];
  setTransactions: (update: (current: Transaction[]) => Transaction[]) => void;
  /** Rilegge il portafoglio dopo un salvataggio. */
  reload: () => Promise<void>;
  /** Porta la pagina sul registro delle operazioni. */
  showTransactions: () => void;
  setError: (message: string) => void;
  setMessage: (message: string) => void;
}

/** Il modulo della nuova operazione (o di quella da correggere) del portafoglio
 *  reale: bozza, anteprima, rateo proposto, controllo dei doppioni e salvataggio. */
export function useTransactionEntry({
  portfolioId, cards, performance, transactions, setTransactions, reload, showTransactions, setError, setMessage,
}: TransactionEntryOptions) {
  const confirm = useConfirm();
  const history = useHistory();
  const [searchParams, setSearchParams] = useSearchParams();
  // ?type= sceglie il tipo del modulo che si apre: un portafoglio nuovo che parte
  // da quello che si possiede oggi comincia dai trasferimenti in ingresso.
  const [form, setForm] = useState<TransactionFormState>(() => {
    const type = searchParams.get("type");
    return { ...emptyTransactionForm(), card_id: searchParams.get("card") || "", ...(type && type in TRANSACTION_TYPE_LABELS ? { type: type as TransactionType } : {}) };
  });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<TransactionFieldErrors>({});
  const [repeating, setRepeating] = useState(false);
  // Il modulo vive in un pannello laterale: si apre solo quando serve. Chiuderlo
  // non scarta la bozza. Arrivando da "Registra operazione" di uno strumento
  // (?card=) o da "Operazione" nella card dell'elenco (?new=1) è già aperto.
  const [entryOpen, setEntryOpen] = useState(() => Boolean(searchParams.get("card") || searchParams.get("new")));
  // Aperto il modulo, la richiesta esce dall'indirizzo: ricaricare non lo riapre.
  useEffect(() => {
    if (!searchParams.get("new") && !searchParams.get("type")) return;
    const next = new URLSearchParams(searchParams); next.delete("new"); next.delete("type");
    setSearchParams(next, { replace: true });
  }, []);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const transactionFormRef = useRef<HTMLDivElement | null>(null);
  // Il campo da riprendere a salvataggio concluso. Durante il salvataggio il
  // fieldset è disabilitato e focus() su un campo disabilitato va perso: si
  // aspetta che il modulo sia di nuovo attivo, non il fotogramma successivo.
  const pendingFocus = useRef<string | null>(null);
  const [focusRequest, setFocusRequest] = useState(0);
  const formBaseline = useRef(JSON.stringify(form));
  const dirty = Boolean(editingId || repeating || JSON.stringify(form) !== formBaseline.current);
  /** Il rateo: finche' non lo scrivi tu, lo propone la app. */
  const accruedAutoFill = useRef(true);
  const [accruedHint, setAccruedHint] = useState<AccruedInterestPreview | null>(null);
  const positions = performance?.positions ?? [];

  const selectedCard = useMemo(
    () => cards.find((card) => card.id === form.card_id) ?? null,
    [cards, form.card_id]
  );
  const terms = entryTerms(form, selectedCard);
  const { cardCurrency, isBond, isPriced, fxFromCache } = terms;
  const unitPrice = useMemo(() => entryUnitPrice(form, selectedCard),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [form.price_mode, form.price, form.total, form.quantity, selectedCard]);

  const entryPayload = transactionPayload(form, selectedCard);
  const entryErrors = validateTransactionForm(form, selectedCard);
  const entryValid = Object.keys(entryErrors).length === 0;
  const previewAmount = entryValid ? transactionCashAmount(entryPayload, selectedCard) : null;
  const previewSummary = entrySummary(form, { valid: entryValid, fxFromCache, cardCurrency, amount: previewAmount });
  const duplicates = entryValid ? similarTransactions(entryPayload, transactions, editingId) : [];
  const instrumentOptions = useMemo(() => instrumentChoices(cards, performance?.positions ?? []), [cards, performance]);

  /** Il rateo proposto dalla app per l'operazione che si sta scrivendo.
   *
   *  Si ricalcola su scheda, data e nominale, che sono i tre numeri da cui
   *  dipende. Non tocca il campo se lo hai gia' scritto tu, e non lo tocca mai
   *  in modifica: correggere un'operazione registrata mesi fa non deve
   *  riscriverne il rateo con quello di oggi.
   */
  useEffect(() => {
    if (!isBond || !isPriced || editingId || !portfolioId) {
      setAccruedHint(null);
      return;
    }
    const quantity = parseDecimal(form.quantity);
    if (!form.card_id || !form.trade_date || !Number.isFinite(quantity) || quantity <= 0) {
      setAccruedHint(null);
      return;
    }
    let alive = true;
    void (async () => {
      try {
        const preview = await getAccruedInterestPreview(portfolioId, {
          card_id: form.card_id,
          trade_date: form.trade_date,
          quantity
        });
        if (!alive) return;
        setAccruedHint(preview);
        if (preview && accruedAutoFill.current) {
          patchForm({ accrued_interest: preview.amount ? String(preview.amount) : "" });
        }
      } catch {
        // Un rateo non proposto non impedisce di registrare l'operazione: si
        // scrive a mano, che e' come si faceva prima che esistesse.
        if (alive) setAccruedHint(null);
      }
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isBond, isPriced, editingId, form.card_id, form.trade_date, form.quantity, portfolioId]);

  function focusEntryNow(field: string) {
    const input = transactionFormRef.current?.querySelector<HTMLInputElement>(`[name="${field}"]`);
    const details = input?.closest("details");
    if (details) details.open = true;
    input?.focus();
  }

  // Il fuoco si sposta dopo il commit che ha montato o riattivato il modulo, non a
  // tempo: un timer scattava mentre si stava già scrivendo in un altro campo, e il
  // testo finiva nel campo sbagliato. L'effetto gira dopo quello del pannello
  // laterale, che all'apertura mette il fuoco sul suo primo comando.
  useEffect(() => {
    if (saving || !pendingFocus.current) return;
    focusEntryNow(pendingFocus.current);
    pendingFocus.current = null;
  }, [saving, focusRequest]);

  function patchForm(patch: Partial<TransactionFormState>) {
    setFieldErrors(current => Object.fromEntries(Object.entries(current).filter(([key]) => !(key in patch))));
    if ((patch.card_id !== undefined && patch.card_id !== form.card_id) ||
      (patch.type !== undefined && patch.type !== form.type)) {
      accruedAutoFill.current = true;
    }
    setForm((current) => patchedForm(current, patch, cards, positions));
  }

  function applyTaxAmount(value: string) {
    patchForm({ tax: value, tax_source: "manual" });
  }

  /** Un modulo nuovo, aperto sul registro delle operazioni. */
  function openFresh(next: TransactionFormState) {
    accruedAutoFill.current = true;
    setRepeating(false);
    setFieldErrors({});
    setEditingId(null);
    setForm(next);
    showTransactions();
    setEntryOpen(true);
  }

  function resetEntry(keepContext = false) {
    accruedAutoFill.current = true;
    const next = keepContext ? continuedTransactionForm(form) : { ...emptyTransactionForm(), trade_date: form.trade_date };
    formBaseline.current = JSON.stringify(next);
    setForm(next);
    setFieldErrors({});
    setEditingId(null);
    setRepeating(false);
    setError("");
  }

  async function submitTransaction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!portfolioId || savingRef.current || history.busy || history.stale) return;
    setFieldErrors(entryErrors);
    if (!entryValid) {
      const field = Object.keys(entryErrors)[0];
      window.requestAnimationFrame(() => focusEntryNow(field));
      return;
    }
    const keepContext = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "continue";
    savingRef.current = true;
    try {
      if (duplicates.length && !await confirm({
        title: "Possibile operazione duplicata",
        message: `Nel registro esiste già ${transactionTypeLabel(form.type).toLowerCase()} sullo stesso strumento, nella stessa data e con gli stessi importi o quantità. Verifica che si tratti di un eseguito distinto.`,
        confirmLabel: editingId ? "Salva comunque" : "Registra comunque",
        cancelLabel: "Torna al modulo"
      })) return;
      setSaving(true);
      setError("");
      setMessage("");
      const saved = editingId
        ? await updateTransaction(portfolioId, editingId, entryPayload)
        : await createTransaction(portfolioId, entryPayload);
      setTransactions(current => [saved, ...current.filter(row => row.id !== saved.id)]);
      setMessage(editingId ? "Operazione aggiornata." : keepContext
        ? "Operazione registrata. Puoi inserire la successiva." : "Operazione registrata.");
      resetEntry(keepContext);
      if (!keepContext) setEntryOpen(false);
      await reload();
      if (keepContext) pendingFocus.current = isPriced ? "quantity" : form.type === "dividend" ? "amount" : "split_ratio";
    } catch (currentError) {
      if (currentError instanceof ApiError && Array.isArray(currentError.detail)) {
        const errors = apiFieldErrors(currentError.detail, form);
        setFieldErrors(errors);
        if (Object.keys(errors).length) pendingFocus.current = Object.keys(errors)[0];
      }
      setError(errorMessage(currentError));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  function startEdit(transaction: Transaction, repeat = false) {
    showTransactions();
    setEntryOpen(true);
    setError("");
    setMessage("");
    accruedAutoFill.current = false;
    setRepeating(repeat);
    setFieldErrors({});
    setEditingId(repeat ? null : transaction.id);
    setForm(formFromTransaction(transaction));
    pendingFocus.current = "trade_date";
    setFocusRequest(request => request + 1);
  }

  function startTransactionFromPlan(row: PlannedTrade) {
    openFresh(formFromPlan(row));
  }

  /** "Registra operazione" dal dettaglio di una posizione: il modulo nuovo, con lo
   *  strumento gia' scelto. */
  function startTransactionFor(cardId: string) {
    openFresh({ ...emptyTransactionForm(), card_id: cardId, trade_date: todayIsoDate() });
  }

  return {
    dirty,
    form, patchForm, fieldErrors, editingId, repeating,
    entryOpen, setEntryOpen, transactionFormRef,
    saving: saving || history.busy,
    selectedCard, ...terms, unitPrice, entryPayload, entryValid, previewSummary, duplicates, instrumentOptions,
    accruedAutoFill, accruedHint, applyTaxAmount,
    resetEntry, submitTransaction, startEdit, startTransactionFromPlan, startTransactionFor,
  };
}
