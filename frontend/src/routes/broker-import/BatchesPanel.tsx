import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { formatDateTime, plural } from "../../lib/format";
import type { BrokerImportState } from "./useBrokerImport";

/** Le importazioni del portafoglio, dalla più recente: si riapre una bozza da qui. */
export default function BatchesPanel({ state, onClose }: { state: BrokerImportState; onClose: () => void }) {
  const { batches, batchId, busy, loading } = state;
  return <SidePanel title="Importazioni precedenti" onClose={onClose}>
    {batches.length ? <ul className="import-batches">
      {batches.map((batch) => {
        const current = batch.id === batchId;
        const parts = [
          plural(batch.row_count, "riga", "righe"),
          batch.recorded_rows ? plural(batch.recorded_rows, "registrata", "registrate") : null,
          batch.excluded_rows ? plural(batch.excluded_rows, "esclusa", "escluse") : null,
          plural(batch.document_count, "documento", "documenti"),
        ].filter(Boolean);
        return <li key={batch.id} className={current ? "is-current" : undefined}>
          <span className="import-batch-date"><b>{formatDateTime(batch.created_at)}</b>
            {current ? <Pill tone="measured">aperta ora</Pill>
              : batch.open_rows ? <Pill tone="estimate">{plural(batch.open_rows, "riga aperta", "righe aperte")}</Pill>
                : <Pill tone="neutral">chiusa</Pill>}
          </span>
          {current ? null : <button type="button" className="button button-small" disabled={busy || loading}
            onClick={async () => { if (await state.changeBatch(batch.id)) onClose(); }}>Riapri</button>}
          <span className="small muted">{parts.join(" · ")}</span>
        </li>;
      })}
    </ul> : <p className="muted">Nessuna importazione per questo portafoglio.</p>}
    <p className="small muted">Le bozze si riprendono quando vuoi: le righe non registrate restano lì. Un file già caricato viene riconosciuto e rimanda alla sua importazione.</p>
  </SidePanel>;
}
