import { formatCurrency } from "../../lib/format";
import { instrumentTypeLabel } from "../../lib/labels";
import {
  emptyTransactionForm,
  parseDecimal,
  priceFactor,
  type TransactionFieldErrors,
  type TransactionFormState
} from "../../lib/transactionEntry";
import { todayIsoDate } from "../../lib/dates";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { PortfolioSummary } from "../../types/portfolio";
import type {
  CouponSuggestion,
  PlannedTrade,
  PortfolioPerformance,
  Transaction
} from "../../types/wealth";

export type Tab = "positions" | "transactions" | "allocation" | "performance" | "actions";

// Società scoperte a ogni click nella tabella "Prime società".
export const COMPANIES_STEP = 20;

/* Posizioni prima, Operazioni in fondo: si usa spesso, ma si raggiunge comunque
   in un clic, e il registro non e' la prima cosa da leggere. */
export const TABS: { value: Tab; label: string }[] = [
  { value: "positions", label: "Posizioni" },
  { value: "performance", label: "Andamento" },
  { value: "allocation", label: "Composizione" },
  { value: "actions", label: "Pianificazione" },
  { value: "transactions", label: "Operazioni" }
];

export function couponKey(suggestion: CouponSuggestion): string {
  return `${suggestion.card_id}|${suggestion.coupon_date}`;
}

/** Come si legge il modulo di un'operazione per lo strumento scelto. */
export function entryTerms(form: TransactionFormState, card: InstrumentCardSummary | null) {
  /** La valuta della scheda scelta: e' quella in cui si inseriscono prezzo e importo,
   *  ed e' l'unica alternativa all'euro per commissioni e imposta. */
  const cardCurrency = (card?.currency ?? "EUR").toUpperCase();
  const isForeign = cardCurrency !== "EUR";
  const isBond = card?.instrument_type === "bond";
  /** Le operazioni che hanno quote e prezzo. Un trasferimento ce li ha: il prezzo e'
   *  il costo di carico che ti porti dietro dall'intermediario di prima. Il rimborso
   *  pure: e' un'uscita al prezzo di rimborso. */
  const isPriced =
    form.type === "buy" ||
    form.type === "sell" ||
    form.type === "redemption" ||
    form.type === "transfer_in";
  const isExit = form.type === "sell" || form.type === "redemption";
  const suffix = isForeign ? ` (${cardCurrency})` : "";
  const priceLabel =
    form.type === "transfer_in"
      ? `${isBond ? "Corso" : "Prezzo"} di carico${suffix}`
      : `${isBond ? "Corso (es. 98,75)" : "Prezzo unitario"}${suffix}`;
  const totalLabel = `${form.type === "transfer_in" ? "Costo di carico totale" : "Totale eseguito"}${suffix}`;
  /** Su un titolo estero il cambio lasciato a 1 non e' un cambio: e' il segnale che il
   *  backend deve prendere il tasso del giorno dell'operazione. Finche' resta cosi', il
   *  flusso in euro qui non lo sappiamo, e stamparne uno calcolato a 1:1 sarebbe un
   *  numero sbagliato scritto con sicurezza -- il tipo di bugia che poi si crede. */
  const fxFromCache = isForeign && parseDecimal(form.fx_rate) === 1;
  return { cardCurrency, isForeign, isBond, isPriced, isExit, suffix, priceLabel, totalLabel, fxFromCache };
}

/** Il prezzo unitario dell'operazione, qualunque dei due modi si sia usato per
 *  arrivarci. E' l'unico numero che il backend riceve: il totale e' solo il modo
 *  di dirlo che il broker stampa sull'eseguito. */
export function entryUnitPrice(form: TransactionFormState, card: InstrumentCardSummary | null): number | null {
  if (form.price_mode === "unit") {
    const price = parseDecimal(form.price);
    return Number.isFinite(price) && price > 0 ? price : null;
  }
  const total = parseDecimal(form.total);
  const quantity = parseDecimal(form.quantity);
  if (!Number.isFinite(total) || total <= 0) return null;
  if (!Number.isFinite(quantity) || quantity <= 0) return null;
  return total / (quantity * priceFactor(card?.instrument_type));
}

/** Cosa fa l'operazione al conto, detto prima di registrarla. Le risposte sono
 *  diverse fra loro, e nessuna e' "flusso sul conto" per tutte. */
export function entrySummary(form: TransactionFormState, { valid, fxFromCache, cardCurrency, amount }: {
  valid: boolean; fxFromCache: boolean; cardCurrency: string; amount: number | null;
}): string {
  if (form.type === "split") return "nessun flusso: moltiplica le quote";
  if (!valid) return "compila i campi";
  if (fxFromCache) return `flusso al cambio ${cardCurrency}→EUR del giorno`;
  if (form.type === "transfer_in") return `capitale investito ${formatCurrency(Math.abs(amount ?? 0))} · non tocca il conto`;
  return `flusso sul conto ${formatCurrency(amount)}`;
}

/** Lo strumento del grafico: quello scelto se c'e' ancora, altrimenti la posizione piu' grande. */
export function chartCard(positions: PortfolioPerformance["positions"], picked: string): string {
  if (positions.some((position) => position.card_id === picked)) return picked;
  const biggest = [...positions].sort((left, right) => (right.market_value ?? 0) - (left.market_value ?? 0))[0];
  return biggest?.card_id ?? "";
}

/** I modelli che un portafoglio reale può inseguire. Serve un'allocazione a
 *  *pesi*: uno a quote non ha percentuali a cui puntare, e non si può riallineare
 *  verso di lui. */
export function followableModels(portfolios: PortfolioSummary[]): { id: string; label: string }[] {
  return portfolios
    .filter((item) => item.kind !== "real" && item.allocation_mode === "weight" && item.position_count > 0)
    .map((item) => ({ id: item.id, label: item.name }));
}

/** Gli strumenti del modulo operazione: prima quelli in portafoglio. */
export function instrumentChoices(cards: InstrumentCardSummary[], positions: PortfolioPerformance["positions"]) {
  const held = new Set(positions.filter((position) => position.quantity > 0).map((position) => position.card_id));
  return [...cards].sort((a, b) => Number(held.has(b.id)) - Number(held.has(a.id)))
    .map((card) => ({
      value: card.id,
      label: card.name ?? card.canonical_symbol ?? card.primary_identifier,
      detail: [...new Set([held.has(card.id) ? "In portafoglio" : instrumentTypeLabel(card.instrument_type),
        card.canonical_symbol, card.yahoo_symbol, card.isin].filter(Boolean))].join(" · "),
      searchText: card.primary_identifier,
    }));
}

/** Un'operazione registrata, rimessa nel modulo per correggerla o ripeterla. */
export function formFromTransaction(transaction: Transaction): TransactionFormState {
  return {
    type: transaction.type,
    card_id: transaction.card_id,
    trade_date: transaction.trade_date,
    quantity: transaction.quantity == null ? "" : String(transaction.quantity),
    // Si rientra sempre dal prezzo unitario: e' cio' che il database conserva, ed
    // e' l'unico dei due numeri che non va ricalcolato per mostrarlo.
    price_mode: "unit",
    price: transaction.price == null ? "" : String(transaction.price),
    accrued_interest: transaction.accrued_interest ? String(transaction.accrued_interest) : "",
    total: "",
    amount: transaction.amount == null ? "" : String(transaction.amount),
    split_ratio: transaction.split_ratio == null ? "" : String(transaction.split_ratio),
    fees: String(transaction.fees ?? 0),
    fees_currency: transaction.fees_currency ?? "EUR",
    tax: String(transaction.tax ?? 0),
    tax_source: transaction.tax_source ?? "legacy",
    tax_currency: transaction.tax_currency ?? "EUR",
    fx_rate: String(transaction.fx_rate ?? 1),
    settlement_currency: transaction.settlement_currency ?? "EUR",
    note: transaction.note ?? "",
  };
}

/** Dal consiglio di riallineamento al modulo: scheda, quantita' indicativa, ultimo
 *  prezzo noto e commissione stimata gia' compilati, data odierna. Il prezzo non e'
 *  un travaso automatico: e' l'ultimo noto, e sta nel campo apposta per essere
 *  corretto con quello dell'eseguito reale. */
export function formFromPlan(row: PlannedTrade): TransactionFormState {
  return {
    ...emptyTransactionForm(),
    type: row.delta_value > 0 ? "buy" : "sell",
    card_id: row.card_id,
    trade_date: todayIsoDate(),
    quantity: row.suggested_quantity ? String(Math.abs(row.suggested_quantity)) : "",
    // Il prezzo di cache porta rumore float (10.187999725341797): nel campo
    // deve arrivare un numero che una persona correggerebbe, non un ticket.
    price: row.last_price != null ? String(Number(row.last_price.toFixed(4))) : "",
    fees: row.commission > 0 ? String(Number(row.commission.toFixed(2))) : "0",
  };
}

/** Il modulo dopo una modifica, con i campi che dipendono da strumento e tipo. */
export function patchedForm(
  current: TransactionFormState,
  patch: Partial<TransactionFormState>,
  cards: InstrumentCardSummary[],
  positions: PortfolioPerformance["positions"],
): TransactionFormState {
  const next = { ...current, ...patch };
  const cardChanged = patch.card_id !== undefined && patch.card_id !== current.card_id;
  if (cardChanged) {
    next.fx_rate = "1";
    next.accrued_interest = "";
    next.tax = "0";
  }
  if (patch.type !== undefined && patch.type !== current.type) {
    next.tax = "0";
    next.accrued_interest = "";
  }
  // Cambiando strumento cambia la valuta ammessa per commissioni e imposta: una
  // scelta rimasta dallo strumento di prima (dollari su un titolo in euro) il
  // backend la rifiuterebbe, quindi si torna all'euro.
  if (patch.card_id !== undefined) {
    const currency = (cards.find((card) => card.id === patch.card_id)?.currency ?? "EUR").toUpperCase();
    const allowed = new Set(["EUR", currency]);
    if (!allowed.has(next.fees_currency)) next.fees_currency = "EUR";
    if (!allowed.has(next.tax_currency)) next.tax_currency = "EUR";
    if (!allowed.has(next.settlement_currency)) next.settlement_currency = "EUR";
  }
  if (patch.settlement_currency !== undefined && patch.settlement_currency !== "EUR") {
    next.fees_currency = patch.settlement_currency;
    next.tax_currency = patch.settlement_currency;
  }
  if (next.type === "redemption" && (patch.type === "redemption" || patch.card_id !== undefined)) {
    prefillRedemption(next, cards, positions);
  }
  return next;
}

/** Il rimborso a scadenza si precompila da solo: la scheda sa gia' quando
 *  (scadenza) e a quanto (prezzo di rimborso, o la pari per un bond), e la
 *  posizione sa quanto nominale c'e' da chiudere. Solo i campi vuoti: cio' che
 *  l'utente ha gia' scritto resta suo. */
function prefillRedemption(
  form: TransactionFormState,
  cards: InstrumentCardSummary[],
  positions: PortfolioPerformance["positions"],
) {
  const card = cards.find((item) => item.id === form.card_id);
  if (!card) return;
  const position = positions.find((item) => item.card_id === form.card_id);
  if (!form.quantity && position && position.quantity > 0) form.quantity = String(position.quantity);
  if (!form.price && form.price_mode === "unit") {
    const price = card.redemption_price ?? (card.instrument_type === "bond" ? 100 : null);
    if (price != null) form.price = String(price);
  }
  if (card.maturity_date) form.trade_date = card.maturity_date;
}

/** Gli errori di validazione del backend sui campi del modulo. Il prezzo scritto
 *  come totale è il campo «totale». */
export function apiFieldErrors(detail: unknown, form: TransactionFormState): TransactionFieldErrors {
  const errors: TransactionFieldErrors = {};
  if (!Array.isArray(detail)) return errors;
  for (const issue of detail) {
    const field = issue?.loc?.at(-1) as keyof TransactionFormState;
    if (field in form) errors[field === "price" && form.price_mode === "total" ? "total" : field] = "Controlla il valore inserito.";
  }
  return errors;
}
