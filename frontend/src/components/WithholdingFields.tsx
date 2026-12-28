import { useEffect, useRef } from "react";
import "../styles/fiscal-display.css";
import DecimalField from "./DecimalField";
import { formatCurrency } from "../lib/format";
import { parseDecimal } from "../lib/transactionEntry";
import type { TaxSource } from "../types/wealth";

type Props = {
  value: string;
  source: TaxSource;
  currency: string;
  foreignCurrency?: string;
  label: string;
  error?: string;
  required?: boolean;
  onAmount: (value: string) => void;
  onSource: (source: TaxSource) => void;
  onCurrency?: (currency: string) => void;
};

export default function WithholdingFields({ value, source, currency, foreignCurrency, label, error, required, onAmount, onSource, onCurrency }: Props) {
  const details = useRef<HTMLDetailsElement>(null);
  useEffect(() => { if ((error || required) && details.current) details.current.open = true; });
  const amount = parseDecimal(value);
  const recorded = source === "manual" || source === "document" || amount > 0;
  // Older clients could save a positive withholding without its provenance.
  // It is still included in the operation; displaying it must not rewrite it.
  const displayedSource = source === "unknown" && amount > 0 ? "legacy" : source;
  const origin = source === "document" ? "da documento" : source === "manual" ? "manuale" : "registrata";
  return <details className="withholding-fields" ref={details}>
    <summary>Imposte già trattenute — opzioni avanzate{recorded && <span className="withholding-recorded"> · Ritenuta {origin}{Number.isFinite(amount) ? `: ${formatCurrency(amount, currency)}` : ""}</span>}</summary>
    <div className="withholding-body">
      <p className="compact-meta">Compila solo per una ritenuta già inclusa nel flusso dell’operazione. Per un addebito separato usa il calcolo automatico.</p>
      <label className="field-stack"><span>Gestione imposta</span><select aria-label="Gestione imposta" value={displayedSource} onChange={e => onSource(e.target.value as TaxSource)}>
        <option value="unknown">Calcolo automatico con addebito separato</option>
        <option value="manual">Trattenuta già inclusa: importo manuale (anche zero)</option>
        {source === "document" && <option value="document">Trattenuta dal documento</option>}
        {displayedSource === "legacy" && <option value="legacy">Valore storico conservato</option>}
      </select></label>
      <DecimalField label={label} name="tax" value={value} onChange={onAmount} error={error} hint={required ? "Dato mancante: completa dal documento." : undefined}>
        {foreignCurrency && onCurrency ? <select aria-label="Valuta imposta" value={currency} onChange={e => onCurrency(e.target.value)}>
          <option value="EUR">EUR</option><option value={foreignCurrency}>{foreignCurrency}</option>
        </select> : <span className="money-unit">{currency}</span>}
      </DecimalField>
    </div>
  </details>;
}
