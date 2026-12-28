import { GuideHelp } from "../../guide/GuideHelp";
import type { RefObject } from "react";
import { FormEvent } from "react";
import DecimalField from "../../components/DecimalField";
import SearchableSelect from "../../components/SearchableSelect";
import TextField from "../../components/TextField";
import OperationTaxPreview from "../../components/OperationTaxPreview";
import WithholdingFields from "../../components/WithholdingFields";
import "../../styles/fiscal-display.css";
import TransactionSummary from "../../components/TransactionSummary";
import { todayIsoDate } from "../../lib/dates";
import { formatDate, formatPrice } from "../../lib/format";
import { parseDecimal, type TransactionFormState } from "../../lib/transactionEntry";
import type { InstrumentCardSummary } from "../../types/instrument";
import type {
  AccruedInterestPreview,
  Transaction,
  TransactionCreatePayload,
  TransactionType
} from "../../types/wealth";

interface Props {
  transactionFormRef: RefObject<HTMLDivElement | null>;
  editingId: string | null;
  repeating: boolean;
  previewSummary: string;
  submitTransaction: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  saving: boolean;
  form: TransactionFormState;
  patchForm: (patch: Partial<TransactionFormState>) => void;
  instrumentOptions: { value: string; label: string; detail: string; searchText: string; }[];
  fieldErrors: Partial<Record<keyof TransactionFormState, string>>;
  isPriced: boolean;
  isBond: boolean;
  priceLabel: string;
  totalLabel: string;
  unitPrice: number | null;
  cardCurrency: string;
  suffix: string;
  isForeign: boolean;
  accruedAutoFill: RefObject<boolean>;
  accruedHint: AccruedInterestPreview | null;
  isExit: boolean;
  applyTaxAmount: (value: string) => void;
  fxFromCache: boolean;
  entryPayload: TransactionCreatePayload;
  selectedCard: InstrumentCardSummary | null;
  entryValid: boolean;
  duplicates: Transaction[];
  loading: boolean;
  resetEntry: (keepContext?: boolean) => void;
}

export default function TransactionForm({
  transactionFormRef,
  editingId,
  repeating,
  previewSummary,
  submitTransaction,
  saving,
  form,
  patchForm,
  instrumentOptions,
  fieldErrors,
  isPriced,
  isBond,
  priceLabel,
  totalLabel,
  unitPrice,
  cardCurrency,
  suffix,
  isForeign,
  accruedAutoFill,
  accruedHint,
  isExit,
  applyTaxAmount,
  entryPayload,
  selectedCard,
  entryValid,
  duplicates,
  loading,
  resetEntry
}: Props) {
  const settledForeign = isForeign && form.settlement_currency === cardCurrency && form.type !== "split" && form.type !== "transfer_in";
  return (
    <div className="transaction-entry" ref={transactionFormRef}>
      <div className="transaction-entry-head">
        <span className="small muted">{previewSummary}</span>
        <GuideHelp topic={form.type === "transfer_in" ? "situazione-attuale" : "operazioni-manuali"} />
      </div>
      {repeating ? <p className="compact-meta">Tutti i campi sono copiati dall’operazione originale e modificabili. Verifica data, prezzo, quantità e spese prima di registrare.</p> : null}
      <form className="form-grid transaction-form" onSubmit={submitTransaction} noValidate>
        <fieldset className="transaction-fields" disabled={saving}>
          <legend className="sr-only">Dati dell’operazione</legend>
          <label className="field-stack compact-field">
            <span>Tipo</span>
            <select value={form.type} onChange={event => patchForm({ type: event.target.value as TransactionType })}>
              <option value="buy">Acquisto</option>
              <option value="sell">Vendita</option>
              <option value="redemption">Rimborso a scadenza</option>
              <option value="dividend">Dividendo/cedola</option>
              <option value="transfer_in">Trasferimento in ingresso</option>
              <option value="split">Split</option>
            </select>
          </label>
          <SearchableSelect label="Strumento" name="card_id" value={form.card_id}
            onChange={card_id => patchForm({ card_id })}
            placeholder="Nome, ticker o ISIN…" options={instrumentOptions} error={fieldErrors.card_id} />
          <TextField label="Data" name="trade_date" value={form.trade_date} type="date"
            max={todayIsoDate()} onChange={trade_date => patchForm({ trade_date })} error={fieldErrors.trade_date} />
          {isPriced ? <>
            <DecimalField label={isBond ? "Nominale" : "Quantità"} name="quantity" value={form.quantity}
              onChange={quantity => patchForm({ quantity })} error={fieldErrors.quantity} />
            <DecimalField label={form.price_mode === "unit" ? priceLabel : totalLabel}
              name={form.price_mode === "unit" ? "price" : "total"}
              value={form.price_mode === "unit" ? form.price : form.total}
              onChange={value => patchForm(form.price_mode === "unit" ? { price: value } : { total: value })}
              error={fieldErrors[form.price_mode === "unit" ? "price" : "total"]}
              hint={form.price_mode === "total" && unitPrice != null
                ? `Prezzo per quota: ${formatPrice(unitPrice)} ${cardCurrency}. Totale esclusi spese e rateo separato.`
                : isBond ? "Corso in percentuale del nominale, es. 98,75." : undefined}>
              <select className="money-mode" aria-label="Modalità prezzo" value={form.price_mode}
                onChange={event => patchForm({ price_mode: event.target.value as TransactionFormState["price_mode"] })}>
                <option value="unit">per quota</option><option value="total">totale</option>
              </select>
            </DecimalField>
          </> : null}
          {form.type === "dividend" ? <DecimalField label={`Importo lordo incassato${suffix}`} name="amount"
            value={form.amount} onChange={amount => patchForm({ amount })} error={fieldErrors.amount} /> : null}
          {form.type === "split" ? <DecimalField label="Rapporto (4 = 4:1, 0,1 = 1:10)" name="split_ratio"
            value={form.split_ratio} onChange={split_ratio => patchForm({ split_ratio })} error={fieldErrors.split_ratio} /> : null}
          {isForeign && form.type !== "split" && form.type !== "transfer_in" ? <label className="field-stack compact-field">
            <span>Regolata su</span>
            <select aria-label="Valuta di regolamento" value={form.settlement_currency}
              onChange={event => patchForm({ settlement_currency: event.target.value })}>
              <option value="EUR">Conto in euro (convertita)</option>
              <option value={cardCurrency}>Sezione in {cardCurrency} del conto</option>
            </select>
          </label> : null}
          {form.type !== "split" ? <DecimalField label="Commissioni" name="fees" value={form.fees}
            onChange={fees => patchForm({ fees })} error={fieldErrors.fees}>
            {settledForeign ? <span className="money-unit">{cardCurrency}</span> : isForeign ? <select aria-label="Valuta commissioni" value={form.fees_currency}
              onChange={event => patchForm({ fees_currency: event.target.value })}>
              <option value="EUR">EUR</option><option value={cardCurrency}>{cardCurrency}</option>
            </select> : <span className="money-unit">EUR</span>}
          </DecimalField> : null}
          {isBond && isPriced ? <DecimalField label={`Rateo di regolamento${suffix}`} name="accrued_interest" value={form.accrued_interest}
            onChange={accrued_interest => { accruedAutoFill.current = false; patchForm({ accrued_interest }); }}
            error={fieldErrors.accrued_interest} hint={accruedHint
              ? `${accruedHint.days_accrued} giorni dal ${formatDate(accruedHint.period_start)}, regolamento ${formatDate(accruedHint.value_date)} · ${accruedHint.day_count_convention}`
              : editingId || repeating ? "Valore dell’operazione originale, modificabile."
                : "Riporta il rateo di regolamento della contabile, anche negativo se comprende rettifiche fiscali."} /> : null}
          {isForeign && form.type !== "split" ? <DecimalField label={`Cambio ${cardCurrency} → EUR`} name="fx_rate"
            value={form.fx_rate} onChange={fx_rate => patchForm({ fx_rate })} error={fieldErrors.fx_rate}
            hint={settledForeign
              ? "Solo per il controvalore in euro (rendimento e fisco): la sezione si muove in valuta. Lascia 1 per il cambio del giorno."
              : "Euro per 1 unità di valuta. Lascia 1 per usare il cambio storico del giorno."} /> : null}
          <p className="transaction-number-hint compact-meta">Decimali con virgola o punto. Con separatori delle migliaia: 1.234,56.</p>
          <details className="transaction-details">
            <summary>Note e dettagli{form.note ? " · nota presente" : ""}</summary>
            <div className="transaction-details-body">
              <TextField label="Note" name="note" value={form.note} onChange={note => patchForm({ note })}
                placeholder="Opzionale" error={fieldErrors.note} />
            </div>
          </details>
          {form.type === "buy" ? <DecimalField label="Tobin tax e altre imposte d’acquisto" name="tax" value={form.tax}
            onChange={tax => patchForm({ tax, tax_source: "manual" })} error={fieldErrors.tax}
            hint="Qui e non fra le commissioni: entra nel carico, ma non nel costo fiscale, perché non è deducibile.">
            {settledForeign ? <span className="money-unit">{cardCurrency}</span> : isForeign ? <select aria-label="Valuta imposta" value={form.tax_currency}
              onChange={event => patchForm({ tax_currency: event.target.value, tax_source: "manual" })}>
              <option value="EUR">EUR</option><option value={cardCurrency}>{cardCurrency}</option>
            </select> : <span className="money-unit">EUR</span>}
          </DecimalField> : null}
          {form.type !== "split" && form.type !== "buy" && (isExit || form.type === "dividend" || parseDecimal(form.tax) > 0 || ["manual", "document"].includes(form.tax_source)) && <WithholdingFields
            key={`${editingId ?? "new"}:${repeating}:${form.type}`}
            value={form.tax} source={form.tax_source} currency={settledForeign ? cardCurrency : form.tax_currency}
            foreignCurrency={isForeign && !settledForeign ? cardCurrency : undefined}
            label={isExit ? "Imposta già trattenuta sulla vendita" : form.type === "dividend" ? "Ritenuta già trattenuta sul dividendo" : "Imposta già inclusa nell’operazione"}
            error={fieldErrors.tax || fieldErrors.tax_currency || fieldErrors.tax_source}
            onAmount={value => isExit ? applyTaxAmount(value) : patchForm({ tax: value, tax_source: "manual" })}
            onSource={source => patchForm({ tax_source: source, ...(source === "unknown" ? { tax: "0" } : {}) })}
            onCurrency={currency => patchForm({ tax_currency: currency, tax_source: "manual" })}
          />}
          <TransactionSummary payload={entryPayload} card={selectedCard} valid={entryValid} />
          {entryValid && <OperationTaxPreview transactions={[entryPayload]} replaceIds={editingId ? [editingId] : []} />}
          {duplicates.length ? <p className="transaction-duplicate" role="status">Possibile duplicato: nel registro {duplicates.length === 1 ? "c’è già un’operazione simile" : "ci sono già operazioni simili"} sullo stesso strumento e nella stessa data. Puoi comunque registrare un eseguito distinto.</p> : null}
          <div className="action-row">
            <button className="cta-button inline-cta" type="submit" disabled={loading || saving}>
              {saving ? "Salvataggio…" : editingId ? "Salva modifiche" : "Registra operazione"}
            </button>
            {!editingId ? <button className="secondary-button" type="submit" value="continue" disabled={loading || saving}>
              Registra e continua
            </button> : null}
            {!editingId && !repeating && <button className="secondary-button" type="button" disabled={saving} onClick={() => resetEntry()}>Annulla compilazione</button>}
            {editingId || repeating ? <button className="secondary-button" type="button" onClick={() => resetEntry()}>
              {editingId ? "Annulla modifica" : "Annulla ripetizione"}
            </button> : null}
          </div>
        </fieldset>
      </form>
    </div>
  );
}
