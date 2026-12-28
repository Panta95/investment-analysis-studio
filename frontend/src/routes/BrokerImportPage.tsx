import { useState } from "react";

import CreationNotice from "../components/CreationNotice";
import OperationTaxPreview from "../components/OperationTaxPreview";
import SidePanel from "../components/ui/SidePanel";
import WarnStrip from "../components/ui/WarnStrip";
import type { TransactionCreatePayload } from "../types/wealth";
import { plural } from "../lib/format";
import BatchesPanel from "./broker-import/BatchesPanel";
import CommitBar from "./broker-import/CommitBar";
import DocumentsCard from "./broker-import/DocumentsCard";
import DocumentViewer from "./broker-import/DocumentViewer";
import ImportHead from "./broker-import/ImportHead";
import MissingCardsCard from "./broker-import/MissingCardsCard";
import RowsCard from "./broker-import/RowsCard";
import { actionable } from "./broker-import/model";
import { useBrokerImport } from "./broker-import/useBrokerImport";
import "../styles/broker-imports.css";

/**
 * L'importazione dei movimenti: si caricano Excel e contabili, si controllano
 * le righe in tabella e si registrano quelle scelte dalla barra in fondo.
 */
export default function BrokerImportPage() {
  const state = useBrokerImport();
  const { preview, error, message, stale, previousDocuments, busy, loading, dirty, viewer } = state;
  const [panel, setPanel] = useState<"batches" | "tax" | null>(null);
  // I riepiloghi degli ordini in più tranche non mancano al portafoglio: se ne registrano gli eseguiti.
  const excluded = preview?.rows.filter((row) => row.status === "excluded" && !row.source.order_summary).length ?? 0;

  return <main className={`workspace-page broker-import-page${viewer ? " has-viewer" : ""}`}>
    <section className="page-section">
      <ImportHead state={state} onBatches={() => setPanel("batches")} />
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <CreationNotice />
      {message ? <div className="status-banner" role="status">{message}</div> : null}
      {stale ? <WarnStrip items={["Il portafoglio è cambiato: salva le correzioni e ricontrolla la bozza prima di registrare."]} /> : null}
      {previousDocuments.length ? <div className="card import-previous">
        <p className="small muted">Questi file sono già in un’importazione: riaprila, oppure aggiungi la contabile come nuova tranche dello stesso ordine.</p>
        <ul>{previousDocuments.map((item, index) => <li key={index}>
          <button type="button" className="button button-small" disabled={busy || loading} onClick={() => void state.changeBatch(item.batch)}>Apri importazione precedente · {item.name}</button>
          {item.file.name.toLowerCase().endsWith(".pdf") ? <button type="button" className="button button-small" disabled={busy || loading || dirty}
            onClick={() => void state.addAsPart(item)}>Aggiungi come nuova tranche · {item.name}</button> : null}
        </li>)}</ul>
      </div> : null}
      <DocumentsCard state={state} />
      {excluded ? <WarnStrip items={[<><b>{plural(excluded, "riga esclusa", "righe escluse")}</b>, per esempio un trasferimento di titoli: l’importazione potrebbe non ricostruire tutto il portafoglio.</>]}
        action={<button type="button" className="link-action" onClick={() => void state.chooseFilter("excluded")}>Vedi</button>} /> : null}
      <MissingCardsCard state={state} />
      <RowsCard state={state} />
    </section>
    {preview && preview.rows.some(actionable) ? <CommitBar state={state} onTax={() => setPanel("tax")} /> : null}
    {viewer ? <DocumentViewer document={viewer} onClose={() => state.showDocument(null)} /> : null}
    {panel === "batches" ? <BatchesPanel state={state} onClose={() => setPanel(null)} /> : null}
    {panel === "tax" ? <SidePanel title="Effetto fiscale della selezione" onClose={() => setPanel(null)}>
      <OperationTaxPreview transactions={state.chosen.map((row) => row.payload as TransactionCreatePayload)}
        replaceIds={state.chosen.map((row) => row.target_id && row.target_id !== "new" ? row.target_id : "")}
        fiscalDates={state.chosen.map((row) => row.source.value_date ?? null)} />
      <p className="small muted">Calcolato come se le operazioni scelte fossero registrate ora. Le imposte addebitate dalla banca arrivano come movimenti a parte.</p>
    </SidePanel> : null}
  </main>;
}
