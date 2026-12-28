import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { request } from "../api/http";
import { deleteInstrumentCard } from "../api/instruments";
import { errorMessage, formatNumber, formatPercent } from "../lib/format";
import type { InstrumentCardSummary } from "../types/instrument";

export interface CardUsageData {
  card_id: string; summary: string; used_elsewhere: boolean; can_delete: boolean; blockers: string[];
  uses: { kind: string; id: string; name: string; href?: string; transaction_count?: number; closed?: boolean;
    positions?: { shares?: number; weight_pct?: number; enabled: boolean }[] }[];
}
interface DeletionPreview extends CardUsageData { preview_token: string; warnings: string[] }
const kinds: Record<string,string> = { real: "Portafoglio reale", model: "Portafoglio modello", benchmark: "Benchmark", target: "Modello target", category: "Classificazione", history: "Cronologia", import: "Importazione", watchlist: "Analisi salvata", mapping: "Associazione CMA", project: "Progetto CMA", replacement: "Storico conservato", note: "Nota personale", preference: "Listing preferito", run: "Risultato CMA" };

function UsageList({ data }: { data: CardUsageData }) {
  return <>
    {data.used_elsewhere && <p className="status-note">Usato anche da altri utenti. I loro collegamenti saranno conservati e i dettagli restano privati.</p>}
    <ul className="card-usage-list">{data.uses.map((use, i) => <li key={`${use.kind}-${use.id}-${i}`}>
      <strong>{kinds[use.kind] || use.kind}: </strong>{use.href ? <Link to={use.href}>{use.name}</Link> : use.name}
      {use.kind === "real" && use.transaction_count != null && <span> · {use.transaction_count} operazioni{use.closed ? " · posizione chiusa" : ""}</span>}
      {use.positions?.map((pos, j) => <span key={j}> · {pos.shares != null ? `${formatNumber(pos.shares)} quote` : formatPercent(pos.weight_pct ?? 0)}{!pos.enabled ? " · disabilitata" : ""}</span>)}
    </li>)}</ul>
  </>;
}

export function CardDeletionDialog({ card, onClose, onDeleted }: { card: InstrumentCardSummary; onClose: () => void; onDeleted: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<DeletionPreview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useLayoutEffect(() => {
    const opener = document.activeElement as HTMLElement;
    dialog.current?.showModal();
    return () => { dialog.current?.close(); opener?.focus(); };
  }, []);
  useEffect(() => {
    let current = true;
    request<DeletionPreview>(`/api/cards/${card.id}/deletion-preview`, {method:"POST"})
      .then(p => { if (current) setPreview(p); }).catch(e => { if (current) setError(errorMessage(e)); });
    return () => { current = false; };
  }, [card.id]);
  async function remove() {
    if (!preview?.can_delete) return;
    setBusy(true); setError("");
    try { await deleteInstrumentCard(card.id, preview.preview_token); onDeleted(); }
    catch (e) { setError(errorMessage(e)); setPreview(null); }
    finally { setBusy(false); }
  }
  return <dialog ref={dialog} className="confirm-dialog card-lifecycle-dialog" role="alertdialog" aria-modal="true" aria-labelledby="card-delete-title"
    onKeyDown={event => {
      if (event.key !== "Tab") return;
      const controls = [...event.currentTarget.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]')].filter(el => el.getClientRects().length > 0);
      const first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last?.focus();}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first?.focus();}
    }}
    onCancel={e => {e.preventDefault(); if (!busy) onClose();}}
    onClick={event => {
      if (busy || event.target !== event.currentTarget) return;
      const rect = event.currentTarget.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) onClose();
    }}>
    <h3 id="card-delete-title">Elimina {card.name}</h3>
    <p>Controlla dove è usata la scheda prima di confermare.</p>
    {error && <p role="alert" className="status-note error-note">{error}</p>}
    {!preview && !error && <p role="status">Verifica degli utilizzi…</p>}
    {preview && <><UsageList data={preview} />
      {preview.blockers.map((v,i) => <p className="status-note" key={i}>{v}</p>)}
      {preview.can_delete ? <p>La scheda, i suoi snapshot e i collegamenti elencati verranno eliminati. I portafogli resteranno presenti.</p> : <p>Eliminazione bloccata. Puoi conservare o archiviare la scheda, oppure sostituire i tuoi collegamenti.</p>}
      {preview.warnings.map((v,i) => <p className="compact-meta" key={i}>{v}</p>)}
    </>}
    <div className="confirm-actions">
      <button autoFocus className="secondary-button" disabled={busy} onClick={onClose}>Annulla</button>
      <button className="secondary-button secondary-button-danger" disabled={busy || !preview?.can_delete} onClick={() => void remove()}>Elimina scheda e collegamenti</button>
    </div>
  </dialog>;
}
