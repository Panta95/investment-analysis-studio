import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import { importDocumentUrl } from "../../api/brokerImports";
import { useAuth } from "../../auth/AuthContext";
import Icon from "../../components/ui/Icon";
import { MoreMenu } from "../../components/ui/Menu";
import { formatDateTime, plural } from "../../lib/format";
import { isPdf } from "./DocumentViewer";
import { rowsPerDocument } from "./model";

/** Oltre questi documenti l'elenco parte chiuso, finché non si sceglie altrimenti. */
const FOLDED_FROM = 5;
const FOLD_KEY = "analisi-import-documenti";

function savedFold(): "open" | "closed" | null {
  try { const value = localStorage.getItem(FOLD_KEY); return value === "open" || value === "closed" ? value : null; }
  catch { return null; }
}
import type { BrokerImportState, UploadProgress } from "./useBrokerImport";

/**
 * I documenti della bozza in una card: a sinistra l'area dove trascinarli (o
 * sceglierli), a destra l'elenco dei file letti con il loro menu. Senza bozza
 * c'è solo l'area di caricamento.
 */
export default function DocumentsCard({ state }: { state: BrokerImportState }) {
  const { isAdmin } = useAuth();
  const { preview, busy, dirty, loading, uploadReferences, uploadProgress } = state;
  const [dragging, setDragging] = useState(false);
  // La scelta fatta con il pulsante vale anche per le prossime bozze.
  const [fold, setFold] = useState(savedFold);
  const many = (preview?.documents.length ?? 0) >= FOLDED_FROM;
  const open = fold ? fold === "open" : !many;
  function toggle() {
    const next = open ? "closed" : "open";
    setFold(next);
    try { localStorage.setItem(FOLD_KEY, next); } catch { /* solo per questa visita */ }
  }
  const input = useRef<HTMLInputElement>(null);
  const disabled = busy || dirty || loading;
  const counts = preview ? rowsPerDocument(preview) : new Map<string, number>();
  const references = new Map(uploadReferences.map((item) => [item.name, item.reference]));
  const unmatched = uploadReferences.filter((item) => !preview?.documents.some((doc) => doc.filename === item.name));

  return <section className={`card import-documents${preview ? "" : " import-documents-empty"}`} aria-label="Documenti">
    <div className={`import-drop${dragging ? " is-dragging" : ""}${disabled ? " is-disabled" : ""}`}
      onDragOver={(event) => { if (disabled) return; event.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => { event.preventDefault(); setDragging(false); if (!disabled) void state.upload(event.dataTransfer.files); }}>
      <Icon name="upload" size={22} />
      <b>{preview ? "Trascina qui altri documenti" : "Trascina qui i documenti"}</b>
      <span>XLSX, XLS e PDF, fino a 10 MB ciascuno</span>
      <label className={`button button-small${disabled ? " is-disabled" : ""}`}>
        Scegli i file
        <input ref={input} className="sr-only" type="file" accept=".xlsx,.xls,.pdf" multiple disabled={disabled}
          onChange={(event) => { void state.upload(event.target.files); event.target.value = ""; }} />
      </label>
      {uploadProgress ? <UploadMeter progress={uploadProgress} />
        : busy || loading ? <span role="status">Operazione in corso…</span> : null}
    </div>
    {preview ? <div className={`import-doc-list${open ? "" : " is-folded"}`}>
      <div className="card-head">
        <h2><button type="button" className="import-doc-toggle" aria-expanded={open} aria-controls="import-doc-items" onClick={toggle}>
          <Icon name={open ? "down" : "right"} size={14} />Documenti della bozza
          <span className="import-doc-count">{plural(preview.documents.length, "documento", "documenti")} · {plural(preview.rows.length, "riga", "righe")}</span>
        </button></h2>
        <div className="card-aside">originali esclusi dai backup: conservali a parte</div>
      </div>
      <ul id="import-doc-items" hidden={!open}>
        {preview.documents.map((doc) => {
          const pdf = isPdf(doc.filename);
          const rows = counts.get(doc.id) ?? 0;
          const reference = references.get(doc.filename);
          return <li key={doc.id} className="import-doc">
            <Icon name="file" size={15} />
            <span className="import-doc-name">
              {doc.available ? <a href={importDocumentUrl(doc.id)} download>{doc.filename}</a> : <>{doc.filename} · file non più disponibile</>}
              <small>{pdf ? "PDF" : "Excel"} · {pdf ? plural(rows, "riga", "righe") : `${plural(rows, "riga letta", "righe lette")}`}{doc.created_at ? ` · ${formatDateTime(doc.created_at)}` : ""}</small>
            </span>
            {isAdmin && reference ? <Link className="button button-small button-quiet" to={`/diagnostics?reference=${encodeURIComponent(reference)}`}>Diagnostica</Link> : null}
            {doc.available ? <MoreMenu label={`Azioni su ${doc.filename}`} items={[
              ...(pdf ? [{ label: "Vedi il documento", icon: "file" as const, onSelect: () => state.showDocument({ id: doc.id, filename: doc.filename }) }] : []),
              { label: "Scarica l'originale", icon: "download", onSelect: () => { window.location.href = importDocumentUrl(doc.id); } },
              { label: "Elimina l'allegato", hint: "i dati estratti restano nella bozza", danger: true, disabled: busy, onSelect: () => void state.removeDocument(doc.id) },
            ]} /> : null}
          </li>;
        })}
      </ul>
    </div> : <p className="import-empty-note">Nuova importazione: carica gli Excel e le contabili da controllare. Le importazioni precedenti restano nello storico e si riaprono da «Importazioni precedenti».</p>}
    {isAdmin && unmatched.length ? <ul className="import-doc-diagnostics">{unmatched.map((item) => <li key={item.reference}>
      <Link to={`/diagnostics?reference=${encodeURIComponent(item.reference)}`}>{item.name} · Apri diagnostica del caricamento</Link>
    </li>)}</ul> : null}
  </section>;
}

/** Quanti documenti sono stati letti, quale è in lavorazione e com'è andata finora. */
function UploadMeter({ progress }: { progress: UploadProgress }) {
  const { total, done, current, read, duplicates, failed } = progress;
  const share = (count: number) => `${(count / total) * 100}%`;
  const outcomes = [
    read ? plural(read, "letto", "letti") : "",
    duplicates ? plural(duplicates, "già presente", "già presenti") : "",
    failed ? plural(failed, "non letto", "non letti") : "",
  ].filter(Boolean).join(" · ");
  return <div className="import-progress">
    <div className="import-progress-head" role="status">
      <b>{current ? `Documento ${done + 1} di ${total}` : "Aggiornamento dell'anteprima…"}</b>
      <span className="figure">{done} / {total}</span>
    </div>
    <div className="import-progress-meter" role="progressbar" aria-label="Documenti elaborati"
      aria-valuemin={0} aria-valuemax={total} aria-valuenow={done} aria-valuetext={`${done} di ${total} documenti elaborati`}>
      <span className="import-progress-done" style={{ width: share(done) }} />
      {current ? <span className="import-progress-current" style={{ left: share(done), width: share(1) }} /> : null}
    </div>
    {current ? <span className="import-progress-file" title={current}>{current}</span> : null}
    {outcomes ? <small>{outcomes}</small> : null}
  </div>;
}
