import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { ImportOrderGroup, ImportRow } from "../../api/brokerImports";
import { useAuth } from "../../auth/AuthContext";
import Icon from "../../components/ui/Icon";
import { formatCurrency } from "../../lib/format";
import { executionLabel } from "../../lib/importOrder";
import { closed, formatExecutionNumber } from "./model";
import { isPdf, locatorPage } from "./DocumentViewer";
import RowEditor, { SourceDetails } from "./RowEditor";
import type { BrokerImportState } from "./useBrokerImport";

/**
 * Il dettaglio di una riga, sotto la riga: che cosa succede alla registrazione
 * e, per le righe aperte, il confronto e i campi da correggere. Le righe chiuse
 * (registrate, unite, escluse) mostrano solo da dove vengono.
 */
export default function RowDetail({ row, group, state }: { row: ImportRow; group?: ImportOrderGroup; state: BrokerImportState }) {
  const { isAdmin } = useAuth();
  const { portfolioId, batchId, busy, dirty } = state;
  const ledger = `/portfolios/real/${portfolioId}?tab=transactions`;
  const execution = executionLabel(row);
  // I PDF da cui viene la riga, ancora sul disco: uno per documento, alla sua pagina.
  const available = new Set(state.preview?.documents.filter((doc) => doc.available).map((doc) => doc.id));
  const pdfs = row.origins.filter((origin, index, all) => isPdf(origin.filename) && available.has(origin.document_id)
    && all.findIndex((other) => other.document_id === origin.document_id) === index);
  const explain: ReactNode[] = [];

  if (group && group.row_ids.length > 1 && !row.source.order_executions) {
    explain.push(<>Questa contabile è una parte dell’<b>ordine {group.broker_order}</b>. Le parti diventano una sola operazione con la quantità totale e il prezzo medio ponderato: usa <b>Aggrega in un’operazione</b> nella riga dell’ordine.</>);
  } else if (group && !row.source.order_executions) {
    explain.push(<>L’<b>ordine {group.broker_order}</b> ha già una tranche registrata: con <b>Aggrega in un’operazione</b> questa contabile si aggiunge alla stessa operazione, che si aggiorna alla registrazione.</>);
  }
  if (row.status === "integration") {
    explain.push(row.source.order_executions
      ? "Gli eseguiti aggiornano i totali dell’ordine già registrato. Alla registrazione si aggiorna la stessa operazione: la liquidità cambia solo della differenza."
      : "Il documento completa un’operazione già registrata. Alla registrazione si aggiorna la stessa operazione, senza duplicarla: la liquidità cambia solo della differenza.");
  }
  if (row.reconciliation?.kind === "merged" && !row.source.order_executions && !closed(row)) {
    explain.push(<><b>Fonti riconciliate</b>: l’Excel e la contabile PDF descrivono la stessa operazione. Resta una sola operazione, con i dettagli del PDF quando ci sono.</>);
  }
  if (row.status === "excluded") explain.push(row.source.order_summary ? row.source.excluded : <>{row.source.excluded ?? "Riga esclusa dall’importazione."} Se serve, registrala a mano con la data e il carico originale.</>);
  if (row.status === "ignored") explain.push("Giro interno fra depositi: titoli spostati fra due dossier, senza compravendita né liquidità. Il portafoglio lo ignora; per vederlo fra le escluse, spegni «Ignora i giri interni fra depositi» nel menu ⋯ dell’importazione.");
  if (row.status === "merged") explain.push("Unita a un’altra riga della bozza, che ha i dettagli completi.");
  if (row.status === "imported") explain.push("Registrata con questa importazione.");
  if (row.status === "already_recorded") explain.push("L’operazione era già nel registro con gli stessi dati: non si registra di nuovo.");
  if (row.status === "missing_transaction") explain.push("L’operazione collegata è stata eliminata. Recuperala dalla Cronologia o controlla il registro prima di una nuova importazione.");
  if (row.status === "incomplete" && row.errors.length) explain.push(<span className="import-errors">{row.errors.join(" ")}</span>);
  if (row.aggregation && row.aggregation.parts > 1 && !row.source.order_executions && !group) explain.push(`${row.aggregation.parts} contabili recuperabili dalle fonti.`);
  if (execution && !row.source.order_executions) explain.push(execution);

  return <div className="import-detail">
    {explain.length ? <div className="import-explain">{explain.map((item, index) => <span key={index}>{item}</span>)}</div> : null}
    {row.source.order_executions ? <div className="import-order-summary">
      <p><strong>Ordine {row.source.broker_order} · {row.source.order_executions.length} eseguiti aggregati</strong></p>
      <p>Quantità / nominale {formatExecutionNumber(row.payload.quantity)} · Prezzo medio ponderato {formatExecutionNumber(row.payload.price)} · Commissioni e spese {formatCurrency(row.payload.fees)}</p>
      <details className="import-fold"><summary>Dettaglio degli eseguiti</summary><ul>{row.source.order_executions.map((part) => <li key={part.execution_part_id || part.broker_id}>
        <strong>{part.broker_id}</strong>{part.occurrence_origin ? <> · {part.occurrence_origin.filename}</> : null} · {part.execution_time || "Orario non disponibile"} · Quantità {formatExecutionNumber(part.payload.quantity)} · Prezzo {formatExecutionNumber(part.payload.price)} · Spese {formatCurrency(part.payload.fees)}
      </li>)}</ul></details>
    </div> : null}
    {closed(row)
      ? <SourceDetails row={row} />
      : <RowEditor key={`${row.id}:${row.version}`} row={row} returnTo={`/portfolios/real/${portfolioId}/imports?batch=${batchId}`}
        busy={busy} dirty={dirty} onDirty={state.setDirty}
        onSave={(fields, target, source) => state.resolve(row, { action: "manual", comparison_row_id: source }, fields, target)}
        onDecision={(decision, target, fields) => state.resolve(row, decision, fields || {}, target)} />}
    <div className="import-detail-actions">
      {pdfs.map((origin) => {
        const viewed = state.viewer?.id === origin.document_id;
        return <button key={origin.document_id} type="button" className="button button-small" aria-pressed={viewed}
          onClick={() => state.showDocument(viewed ? null : { id: origin.document_id, filename: origin.filename, page: locatorPage(origin.locator) })}>
          <Icon name="file" size={13} />{pdfs.length > 1 ? `Vedi ${origin.filename}` : viewed ? "Chiudi il documento" : "Vedi il documento"}
        </button>;
      })}
      {row.transaction_id && row.status === "imported" ? <Link className="button button-small button-quiet" to={ledger}>Apri nel registro</Link> : null}
      {row.status === "excluded" ? <Link className="button button-small" to={`${ledger}&new=1`}>Nuova operazione a mano</Link> : null}
      {isAdmin && row.diagnostic_reference && (row.errors.length > 0 || row.reconciliation?.kind === "conflict")
        ? <Link className="button button-small button-quiet" to={`/diagnostics?reference=${encodeURIComponent(row.diagnostic_reference)}`}>Apri diagnostica</Link> : null}
      {!row.transaction_id && !row.merged_into
        ? <button type="button" className="button button-small button-quiet import-remove" disabled={busy || dirty} onClick={() => void state.removeRow(row)}>Elimina dalla bozza</button> : null}
    </div>
  </div>;
}
