import { useState } from "react";
import type { ImportDecision, ImportRow, ImportSource } from "../../api/brokerImports";
import { formatDate } from "../../lib/format";
import { transactionTypeLabel } from "../../lib/labels";

const numbers = new Intl.NumberFormat("it-IT", { maximumFractionDigits: 8 });
const labels: [string, string][] = [
  ["isin", "ISIN"], ["currency", "Valuta"],
  ["broker_order", "Riferimento ordine"], ["broker_id", "Riferimento eseguito"],
  ["trade_date", "Data operazione"], ["execution_time", "Ora eseguito"], ["type", "Operazione"],
  ["quantity", "Quantità / nominale"], ["price", "Prezzo / corso"], ["fees", "Commissioni e spese"],
  ["tax", "Imposte"], ["rateo_lordo", "Rateo lordo"], ["ritenuta_rateo", "Ritenuta sul rateo"],
  ["tax_source", "Origine dell’imposta"],
  ["ritenuta_disaggio", "Ritenuta sul disaggio"], ["accrued_interest", "Rateo di regolamento"], ["total", "Totale contabile"],
];
function values(source?: ImportSource): Record<string, unknown> {
  return source ? { ...source, ...source.details, ...source.payload } : {};
}
function display(key: string, value: unknown): string {
  if (value == null || value === "") return "—";
  if (key === "trade_date") return formatDate(value);
  if (key === "tax_source") return ({ unknown: "Non indicata", legacy: "Valore storico", document: "Dal documento", manual: "Indicata manualmente" } as Record<string, string>)[String(value)] ?? String(value);
  if (typeof value === "number") return numbers.format(value);
  if (key === "type") return transactionTypeLabel(String(value));
  return String(value);
}

export default function ImportComparison({ row, disabled, target, onTarget, onChoose, onCorrect }: {
  row: ImportRow; disabled: boolean; target: string | null; onTarget: (id: string) => void;
  onChoose: (choice: ImportDecision, target?: string | null) => Promise<void>;
  onCorrect: (document: ImportRow["review"]["documents"][number], donor?: string) => void;
}) {
  const docs = row.review.documents;
  const [otherIndex, setOtherIndex] = useState(() => {
    const unchecked = docs.findIndex(doc => doc.needs_review);
    if (unchecked >= 0) return unchecked;
    const reference = docs[0]?.extracted?.broker_id;
    const index = docs.findIndex((doc, i) => i > 0 && reference && doc.extracted?.broker_id === reference);
    return index > 0 ? index : 1;
  });
  const [documentIndex, setDocumentIndex] = useState(0);
  const existing = row.review.transactions.find(t => t.id === target);
  const other = docs[otherIndex];
  const peers = docs.filter((doc, i) => i !== otherIndex && other?.extracted?.broker_id && doc.extracted?.broker_id === other.extracted.broker_id);
  const first = existing ? docs[documentIndex] : peers.find(doc => doc.accepted) || peers[0] || docs[0];
  const left: Record<string, unknown> = existing ? { ...existing, total: Math.abs(existing.amount_eur) } : values(first?.extracted);
  const right = existing ? values(first?.extracted) : values(other?.extracted);
  const hasPair = !!first && (!!other || !!existing);
  const aggregation = row.review.aggregations.find(option => {
    const contains = (doc: typeof first) => doc && option.documents.some(d => d.document_id === doc.document_id && d.locator === doc.locator);
    return existing ? option.target_id === existing.id && contains(first) : contains(first) && contains(other);
  });
  const title = (doc: typeof first) => `Documento ${docs.indexOf(doc) + 1} · ${doc.filename} · ${doc.locator}${doc.needs_review ? " · Da verificare" : doc.accepted ? " · Fonte scelta" : ""}`;
  const chooseDocument = (doc: typeof first) => onChoose({
    action: "use_document", document_id: doc.document_id, locator: doc.locator,
    comparison_row_id: doc.comparison_row_id || (existing ? undefined : (doc === first ? other?.comparison_row_id : first?.comparison_row_id)) || undefined,
  }, target);
  return <section className="import-review" aria-label="Confronto delle fonti">
    <div className="import-review-explanation">
      <strong>{row.source.order_error ? "L’ordine non è ancora aggregabile" : row.status === "duplicate" ? "Verifica se è la stessa operazione" : row.reconciliation.kind === "conflict" ? "Le fonti riportano valori diversi" : row.status === "integration" ? "Controlla l’aggiornamento proposto" : "Controlla i dati prima di registrare"}</strong>
      <p>{row.source.order_executions ? "I documenti descrivono i singoli eseguiti. La proposta complessiva dell’ordine è riportata sotto." : "Le colonne mostrano i valori originali. Scegli la fonte corretta oppure apri «Correggi i dati»."}</p>
      {row.review.order_members > 1 && !row.source.order_executions && <p>{row.review.order_members} eseguiti riconosciuti per questo ordine. Risolvi il problema indicato per ricalcolare il gruppo.</p>}
    </div>
    {row.review.transactions.length > 0 && <div className="import-comparison-choices"><strong>Operazioni nel registro da confrontare</strong>{row.review.transactions.map((t, i) => <button type="button" className="button button-small" key={t.id} data-transaction-id={t.id} aria-pressed={target === t.id} onClick={() => onTarget(t.id)} disabled={disabled}>
      Operazione {i + 1} · {formatDate(t.trade_date)} · Quantità {display("quantity", t.quantity)} · Prezzo {display("price", t.price)}
    </button>)}</div>}
    {!existing && docs.length > 2 && <div className="import-comparison-choices"><strong>Documento da confrontare</strong>{docs.filter(doc => doc !== first).map(doc => <button type="button" className="button button-small" key={`${doc.document_id}:${doc.locator}`} aria-pressed={otherIndex === docs.indexOf(doc)} onClick={() => setOtherIndex(docs.indexOf(doc))} disabled={disabled}>{title(doc)}</button>)}</div>}
    {existing && docs.length > 1 && <div className="import-comparison-documents"><strong>Documento da confrontare con il registro</strong>{docs.map((doc, i) => <button type="button" className="button button-small" key={`${doc.document_id}:${doc.locator}`} aria-pressed={documentIndex === i} onClick={() => setDocumentIndex(i)} disabled={disabled}>{title(doc)}</button>)}</div>}
    {hasPair && <div className="import-source-comparison">
      <div className="import-comparison-head"><span className="import-comparison-spacer">Campo</span><strong>{existing ? "Operazione nel registro" : title(first)}</strong><strong>{existing ? title(first) : title(other)}</strong></div>
      {labels.map(([key, label]) => <div className="import-comparison-field" data-different={(left[key] ?? null) !== (right[key] ?? null) || undefined} key={key}>
        <span>{label}</span><div><span className="sr-only">{existing ? "Nel registro" : "Primo documento"}: </span>{display(key, left[key])}</div><div><span className="sr-only">{existing ? "Documento" : "Secondo documento"}: </span>{display(key, right[key])}</div>
      </div>)}
      <div className="import-comparison-actions">
        <span className="import-comparison-spacer" aria-hidden="true" />
        {existing ? <div>{existing.can_keep && <><button type="button" className="button button-small" disabled={disabled} onClick={() => void onChoose({ action: "keep_existing" }, existing.id)}>Mantieni l’operazione registrata</button><p>Conserva i valori nel registro. Non aggiunge una transazione e non modifica la liquidità.</p></>}</div>
          : <div><button type="button" className="button button-small" disabled={disabled || !first.can_use} onClick={() => void chooseDocument(first)}>Usa i dati di questo documento</button><p>Usa {title(first)} per l’eseguito confrontato.</p><button type="button" className="button button-small" disabled={disabled || !first.can_use} onClick={() => onCorrect(first, other?.comparison_row_id || undefined)}>Correggi i dati di questo documento</button></div>}
        <div><button type="button" className="button button-small" disabled={disabled || !(existing ? first : other).can_use} onClick={() => void chooseDocument(existing ? first : other)}>Usa i dati di questo documento</button><p>Usa {title(existing ? first : other)} per l’eseguito confrontato.{existing && " La transazione sarà aggiornata soltanto alla conferma finale."}</p><button type="button" className="button button-small" disabled={disabled || !(existing ? first : other).can_use} onClick={() => onCorrect(existing ? first : other, (existing ? first.comparison_row_id : other.comparison_row_id || first.comparison_row_id) || undefined)}>Correggi i dati di questo documento</button></div>
      </div>
    </div>}
    {aggregation && <div className="import-order-summary import-aggregate-choice">
      <strong>Sono due tranche dello stesso ordine?</strong>
      <p>Conferma che entrambe le contabili rappresentano quantità effettivamente eseguite. I valori dei due PDF verranno sommati, anche se il riferimento eseguito è uguale.</p>
      <dl className="import-source-data">
        <div><dt>Quantità totale / nominale</dt><dd>{display("quantity", aggregation.preview.quantity)}</dd></div>
        <div><dt>Prezzo medio ponderato / corso</dt><dd>{display("price", aggregation.preview.price)}</dd></div>
        <div><dt>Controvalore netto totale</dt><dd>{display("total", aggregation.preview.total)} €</dd></div>
        <div><dt>Commissioni e spese totali</dt><dd>{display("fees", aggregation.preview.fees)} €</dd></div>
      </dl>
      <button type="button" className="button button-small" disabled={disabled} onClick={() => void onChoose({ action: "aggregate_parts", documents: aggregation.documents, comparison_row_id: aggregation.comparison_row_id || undefined }, aggregation.target_id)}>Aggrega queste due tranche</button>
      <p>Prepara un’unica operazione con {aggregation.preview.parts} tranche. {aggregation.target_id ? "La transazione esistente sarà aggiornata" : "La transazione sarà registrata"} soltanto alla conferma finale.</p>
    </div>}
    {row.review.comparisons.filter(c => c.overrides.length > 0 && [first?.comparison_row_id, other?.comparison_row_id].includes(c.row_id)).map(c => <div className="import-proposal" key={c.row_id}><strong>Correzioni già salvate nell’altra bozza</strong><p>Questi valori sono stati modificati manualmente. Le colonne sopra conservano i valori originali dei documenti.</p><dl className="import-source-data">{c.overrides.filter(key => key !== "card_id").map(key => <div key={key}><dt>{labels.find(([k]) => k === key)?.[1] || (key === "note" ? "Nota" : key)}</dt><dd>{display(key, c.payload[key as keyof typeof c.payload])}</dd></div>)}</dl></div>)}
    {row.review.can_distinct && (row.status === "duplicate" || row.reconciliation.kind === "conflict") && <div className="import-distinct-choice"><button type="button" className="button button-small" disabled={disabled} onClick={() => void onChoose({ action: "distinct" }, "new")}>È un’operazione distinta</button><p>Prepara una nuova transazione. Scegli solo se i documenti descrivono due operazioni effettivamente diverse.</p></div>}
    {(row.source.order_executions || row.overrides.length > 0 || existing || row.reconciliation.resolved) && <div className="import-proposal"><strong>Proposta da registrare{row.source.order_executions ? " · totale dell’ordine" : ""}</strong><dl className="import-source-data">{["quantity", "price", "fees", "tax", "accrued_interest"].map(key => <div key={key}><dt>{labels.find(([k]) => k === key)?.[1]}{row.overrides.includes(key) && " · corretto manualmente"}</dt><dd>{display(key, row.payload[key as keyof typeof row.payload])}</dd></div>)}<div><dt>Variazione di liquidità alla conferma</dt><dd>{display("total", row.cash_change)} {row.cash_currency && row.cash_currency !== "EUR" ? row.cash_currency : "€"}</dd></div></dl></div>}
    {disabled && <p>Salva le correzioni in corso prima di scegliere un’altra fonte.</p>}
  </section>;
}
