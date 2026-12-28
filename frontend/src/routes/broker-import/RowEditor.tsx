import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { ImportDecision, ImportRow } from "../../api/brokerImports";
import { useAuth } from "../../auth/AuthContext";
import DecimalField from "../../components/DecimalField";
import Icon from "../../components/ui/Icon";
import WithholdingFields from "../../components/WithholdingFields";
import { copyText } from "../../lib/clipboard";
import { formatCurrency, formatDate } from "../../lib/format";
import { TRANSACTION_TYPE_LABELS } from "../../lib/labels";
import { parseDecimal } from "../../lib/transactionEntry";
import type { TaxSource, TransactionCreatePayload } from "../../types/wealth";
import ImportComparison from "./ImportComparison";
import { formatExecutionNumber } from "./model";

const FIELDS = [
  { key: "quantity", label: "Quantità / nominale" },
  { key: "price", label: "Prezzo eseguito / corso" },
  { key: "amount", label: "Importo lordo" },
  { key: "fees", label: "Commissioni e spese" },
  { key: "tax", label: "Imposta già inclusa nel totale" },
  { key: "accrued_interest", label: "Rateo di regolamento" },
] as const;

/**
 * Il controllo di una riga aperta: il confronto fra le fonti (o con
 * l'operazione registrata) e i campi da correggere. Le correzioni restano nella
 * bozza; si registrano solo dalla barra in fondo.
 */
export default function RowEditor({ row, returnTo, busy, dirty, onDirty, onSave, onDecision }: {
  row: ImportRow;
  returnTo: string;
  busy: boolean;
  dirty: boolean;
  onDirty: (value: boolean) => void;
  onSave: (fields: Partial<TransactionCreatePayload>, target: string | null, source?: string) => Promise<void>;
  onDecision: (decision: ImportDecision, target?: string | null, fields?: Partial<TransactionCreatePayload>) => Promise<void>;
}) {
  const { isAdmin } = useAuth();
  const initial: Record<string, string> = Object.fromEntries(FIELDS.map((f) => [f.key, row.payload[f.key] == null ? "" : String(row.payload[f.key])]));
  const [values, setValues] = useState(initial);
  const [taxSource, setTaxSource] = useState<TaxSource>(row.payload.tax_source ?? "unknown");
  const [card, setCard] = useState(row.payload.card_id || "");
  const [note, setNote] = useState(row.payload.note || "");
  const [target, setTarget] = useState(row.target_id || (row.review.transactions.length === 1 ? row.review.transactions[0].id : ""));
  const [error, setError] = useState("");
  const changed = useRef(new Set<string>());
  const [correction, setCorrection] = useState<{ document: ImportRow["review"]["documents"][number]; donor?: string } | null>(null);
  const [correctionsOpen, setCorrectionsOpen] = useState(row.missing.length > 0 || (!row.review.transactions.length && row.review.documents.length < 2));
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [isinCopy, setIsinCopy] = useState<"" | "done" | "failed">("");

  async function copyIsin(isin: string) {
    setIsinCopy(await copyText(isin) ? "done" : "failed");
  }

  function change(key: string, value: string) { changed.current.add(key); setValues((v) => ({ ...v, [key]: value })); onDirty(true); }
  async function save() {
    const fields: Partial<TransactionCreatePayload> = {};
    const errors: Record<string, string> = {};
    for (const f of FIELDS) if (changed.current.has(f.key)) {
      const value = parseDecimal(values[f.key]);
      if (!Number.isFinite(value) || (f.key !== "accrued_interest" && value < 0) || (["quantity", "price", "amount"].includes(f.key) && value === 0)) {
        errors[f.key] = f.key === "accrued_interest" ? "Inserisci un importo valido, anche negativo." : "Inserisci un importo valido: quantità e prezzi devono essere maggiori di zero.";
        continue;
      }
      fields[f.key] = value;
    }
    if (changed.current.has("tax_source")) fields.tax_source = taxSource;
    setFieldErrors(errors);
    if (Object.keys(errors).length) { setError("Controlla i campi evidenziati."); return; }
    if (card !== row.payload.card_id) fields.card_id = card;
    if (note !== (row.payload.note || "")) fields.note = note;
    if (correction) {
      await onDecision({ action: "manual", document_id: correction.document.document_id, locator: correction.document.locator, comparison_row_id: correction.donor }, target || null, fields);
    } else await onSave(fields, target || null, row.reconciliation.source_row_id);
  }
  // Un titolo in valuta: importi del documento in valuta, liquidità del conto in euro.
  const currency = (row.source.currency || "EUR").toUpperCase();
  const foreign = currency !== "EUR";
  /** Senza cambio: il totale resta in valuta e va sulla sezione in valuta. */
  const settled = foreign && row.payload.settlement_currency === currency;
  const inCurrency = (label: string, key: string) => foreign && key !== "quantity" ? `${label} (${currency})` : label;
  const createParams = new URLSearchParams({ isin: row.source.isin || "", name: row.source.name || "", returnTo, ...(foreign ? { currency } : {}) });
  // Zurich non riporta l'ISIN: si sceglie la scheda per la denominazione della banca.
  const byName = Boolean(row.source.instrument_key);
  const visibleFields = FIELDS.filter((f) => f.key !== "tax")
    .filter((f) => row.payload.type === "dividend" ? !["quantity", "price", "accrued_interest"].includes(f.key) : f.key !== "amount");

  return <div className="import-editor" inert={busy}>
    <ImportComparison row={row} disabled={busy || dirty} target={target || null} onTarget={setTarget} onChoose={onDecision}
      onCorrect={(document, donor) => {
        setCorrection({ document, donor });
        setTaxSource(document.extracted?.payload.tax_source ?? row.payload.tax_source ?? "unknown");
        setValues(Object.fromEntries(FIELDS.map((f) => [f.key, document.extracted?.payload[f.key] == null ? "" : String(document.extracted.payload[f.key])])));
        changed.current.clear(); setFieldErrors({}); setError(""); setCorrectionsOpen(true);
      }} />
    <details className="import-fold import-corrections" open={correctionsOpen} onToggle={(e) => setCorrectionsOpen(e.currentTarget.open)}>
      <summary>Correggi i dati</summary>
      <div className="import-fold-body">
        {correction ? <p><strong>Correzione di {correction.document.filename} · {correction.document.locator} · documento {row.review.documents.indexOf(correction.document) + 1}</strong></p> : null}
        <p className="small muted">Le correzioni cambiano la proposta; i valori originali dei documenti restano consultabili. {target && target !== "new" ? "Alla registrazione si aggiorna l’operazione scelta nel confronto." : "Si registra soltanto dalla barra in fondo."}</p>
        <div className="import-source-summary">
          <strong>{row.source.order_executions ? "Ordine aggregato" : "Documento"}</strong>
          <span>Totale {formatCurrency(row.source.total, settled ? currency : "EUR")}{settled ? ` · regolata in ${currency} sulla sezione in valuta del conto` : ""}{foreign && row.source.details.totale_valuta != null ? ` (${formatCurrency(Number(row.source.details.totale_valuta), currency)} al cambio ${formatExecutionNumber(Number(row.source.details.cambio))})` : ""} · valuta {row.source.value_date ? formatDate(row.source.value_date) : "—"}{row.source.execution_time ? ` · ore ${row.source.execution_time}` : ""}</span>
          {row.source.broker_id ? <span>Riferimento eseguito: {row.source.broker_id}</span> : null}
          {row.source.isin ? <span className="import-isin">ISIN <code className="figure">{row.source.isin}</code>
            <button type="button" className="button button-quiet button-small" onClick={() => void copyIsin(row.source.isin!)}>
              <Icon name={isinCopy === "done" ? "ok" : "file"} />{isinCopy === "done" ? "Copiato" : "Copia"}
            </button>
            {isinCopy === "failed" ? <span className="muted">Copia non riuscita: seleziona il codice e copialo a mano.</span> : null}
          </span> : null}
        </div>
        <label className="field-stack"><span>{byName ? `Strumento «${row.source.name}»` : "Strumento"}</span>
          <select value={card} disabled={busy} onChange={(e) => { setCard(e.target.value); onDirty(true); }}>
            <option value="">Seleziona una scheda</option>
            {row.cards.map((c) => <option key={c.id} value={c.id}>{c.name}{c.exchange ? ` · ${c.exchange}` : ""}{byName && c.isin ? ` · ${c.isin}` : ""}{byName && c.currency && c.currency !== "EUR" ? ` · ${c.currency}` : ""}</option>)}
          </select>
        </label>
        {byName ? <p className="small muted">La banca non indica l’ISIN: la scheda scelta vale per tutte le righe «{row.source.name}» e per i prossimi import.</p> : null}
        {(!row.cards.length || (byName && !row.source.alias_card_id)) && !isAdmin ? <p className="small muted">{byName ? "Se la scheda non c’è, chiedi all’amministratore di crearla, poi ricontrolla la bozza." : "Chiedi all’amministratore di creare la scheda per questo ISIN, poi ricontrolla la bozza."}</p> : null}
        {(!row.cards.length || (byName && !row.source.alias_card_id)) && isAdmin && dirty ? <p className="small muted">Salva le modifiche alla bozza prima di creare la scheda.</p> : null}
        {(!row.cards.length || (byName && !row.source.alias_card_id)) && isAdmin && !dirty ? <Link to={`/instruments/new?${createParams}`}>Crea la scheda dello strumento · la bozza è già salvata</Link> : null}
        <div className="import-field-grid">
          {visibleFields.map((f) => <DecimalField key={f.key} label={inCurrency(f.key === "price" && row.source.order_executions ? "Prezzo medio ponderato / corso" : f.label, f.key)}
            name={f.key} error={fieldErrors[f.key]} value={values[f.key]} onChange={(v) => change(f.key, v)}
            hint={row.overrides.includes(f.key) ? "Valore corretto manualmente" : row.missing.includes(f.key) ? "Dato mancante: completa dal PDF" : undefined} />)}
        </div>
        <WithholdingFields value={values.tax} source={taxSource} currency={foreign ? currency : "EUR"} label={inCurrency("Imposta già inclusa nel totale", "tax")}
          error={fieldErrors.tax} required={row.missing.includes("tax")}
          onAmount={(value) => { change("tax", value); changed.current.add("tax_source"); setTaxSource("manual"); }}
          onSource={(source) => { changed.current.add("tax_source"); setTaxSource(source); onDirty(true); if (source === "unknown") change("tax", "0"); }} />
        <label className="field-stack"><span>Nota</span><textarea value={note} maxLength={2000} onChange={(e) => { setNote(e.target.value); onDirty(true); }} /></label>
        {Number(row.source.details.ritenuta_disaggio) !== 0 && row.source.details.ritenuta_disaggio != null ? <p className="small muted">Il rateo di regolamento comprende le rettifiche della contabile: rateo lordo meno ritenuta sul rateo e sul disaggio. Il dettaglio originale resta consultabile qui sotto.</p> : null}
        {taxSource === "unknown" ? <p className="small muted">La contabile non indica una ritenuta inclusa. Il totale del documento resta invariato; il calcolo fiscale e l’eventuale addebito separato sono in «Effetto fiscale», nella barra in fondo.</p> : null}
        <SourceDetails row={row} />
        {error ? <p role="alert" className="import-errors">{error}</p> : null}
        <div><button type="button" className="button button-primary button-small" disabled={busy} onClick={() => void save()}>Salva correzioni e ricontrolla</button></div>
      </div>
    </details>
  </div>;
}

const SOURCE_LABELS: Record<string, string> = {
  broker_order: "Riferimento ordine", broker_id: "Riferimento eseguito", execution_time: "Ora eseguito", type: "Operazione",
  trade_date: "Data operazione", quantity: "Quantità / nominale", price: "Prezzo eseguito", amount: "Importo lordo",
  fees: "Commissioni e spese", tax: "Imposte", accrued_interest: "Rateo di regolamento", rateo_lordo: "Rateo lordo",
  ritenuta_rateo: "Ritenuta rateo", disaggio_emissione: "Disaggio di emissione", ritenuta_disaggio: "Ritenuta disaggio",
  coefficiente_indicizzazione: "Coefficiente di indicizzazione", mercato: "Mercato", intermediario: "Intermediario",
  fase: "Fase di negoziazione", esecuzione: "Modalità di esecuzione", eseguiti: "Eseguiti dell’ordine", commissioni: "Commissioni",
  ritenuta: "Ritenuta", prezzo_medio_carico: "Prezzo medio di carico della banca", risultato_lordo: "Risultato lordo della banca",
  operazione: "Causale", stato: "Stato", codice_titolo: "Codice titolo della banca", ordine: "Ordine", cambio: "Cambio (valuta per 1 €)", totale_valuta: "Totale in valuta",
  regolata_in: "Regolata in (sezione in valuta del conto)",
  controvalore_mercato: "Controvalore di mercato", ritenute: "Ritenute", rateo_netto: "Rateo netto", spese: "Commissioni, spese e tasse",
  rettifica_rateo: "Rateo netto meno rateo registrato (rettifiche non dettagliate)", lordo: "Importo lordo",
  altre_ritenute: "Ritenute non elencate nel PDF", prezzo_percentuale: "Prezzo in percentuale del nominale",
  prezzo_eseguito: "Prezzo eseguito (quello registrato riproduce il controvalore)",
  "Data operazione": "Data operazione", "Data valuta": "Data valuta", Titolo: "Titolo", Causale: "Causale",
};
const HIDDEN = ["card_id", "fx_rate", "fees_currency", "tax_currency", "tax_source", "settlement_currency"];

/** I valori letti da ogni fonte della riga, così come stanno nel documento. */
export function SourceDetails({ row }: { row: ImportRow }) {
  return <div className="import-source-details">
    {row.origins.map((origin) => {
      const source = origin.extracted || row.source;
      const entries = Object.entries({ broker_order: source.broker_order, broker_id: source.broker_id, execution_time: source.execution_time, ...source.details, ...source.payload })
        .filter(([key]) => !HIDDEN.includes(key));
      return <details key={`${origin.document_id}:${origin.locator}`} className="import-fold">
        <summary>Valori della fonte · {origin.filename} · {origin.locator}</summary>
        <dl className="import-source-data">{entries.map(([key, value]) => <div key={key}>
          <dt>{SOURCE_LABELS[key] || key}</dt><dd>{value == null ? "—" : TRANSACTION_TYPE_LABELS[String(value)] || String(value)}</dd>
        </div>)}</dl>
      </details>;
    })}
  </div>;
}
