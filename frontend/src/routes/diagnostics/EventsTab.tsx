import { useState, type ReactNode } from "react";

import type { DiagnosticEvent } from "../../api/diagnostics";
import Icon from "../../components/ui/Icon";
import { copyText } from "../../lib/clipboard";
import { FiltersBar } from "./FiltersBar";
import { EVENT_NAMES, eventContext, eventReference, eventTime, levelClass, type DiagnosticsFilters } from "./model";

/**
 * Il registro eventi: livello in sigla colorata, nome in chiaro, contesto e
 * durata; il JSON si apre nella riga con Copia e "Filtra per riferimento".
 */
export function EventsTab({ events, loaded, filters, onFilters, pager }: {
  events: DiagnosticEvent[];
  loaded: boolean;
  filters: DiagnosticsFilters;
  onFilters: (changes: Partial<DiagnosticsFilters>) => void;
  pager: ReactNode;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const [copied, setCopied] = useState<{ id: string; ok: boolean } | null>(null);

  async function copy(event: DiagnosticEvent) {
    setCopied({ id: event.id, ok: await copyText(JSON.stringify(event, null, 2)) });
  }

  return <section className="card">
    <FiltersBar filters={filters} onChange={onFilters} />
    {filters.group ? <div className="diag-chips">
      <span className="pill pill-info diag-chip">Eventi del problema: {filters.group.title}
        <button type="button" className="icon-button" aria-label="Togli il filtro del problema" onClick={() => onFilters({ group: null })}>
          <Icon name="close" size={10} />
        </button>
      </span>
    </div> : null}
    {!loaded ? <p className="muted">Caricamento del registro…</p> : <div className="table-scroll">
      <table className="data-table diag-events">
        <thead><tr><th>Ora</th><th>Livello</th><th>Evento</th><th className="num">Durata</th><th><span className="sr-only">Dettagli</span></th></tr></thead>
        {events.map((event) => {
          const isOpen = open === event.id;
          const name = EVENT_NAMES[event.event] ?? event.event;
          const reference = eventReference(event);
          const toggle = () => { setOpen(isOpen ? null : event.id); setCopied(null); };
          return <tbody key={event.id} className={`diagnostics-event diag-${levelClass(event.level)}`}>
            <tr className={`clickable-row${isOpen ? " is-open" : ""}`} onClick={toggle}>
              <td className="figure diag-time"><time dateTime={event.timestamp}>{eventTime(event.timestamp)}</time></td>
              <td><span className={`lvl lvl-${levelClass(event.level)}`}>{event.level}</span></td>
              <td className="diag-event-main"><b>{name}</b><span className="sub">{eventContext(event)}</span></td>
              <td className="num">{event.duration_ms != null ? `${event.duration_ms.toLocaleString("it-IT")} ms` : ""}</td>
              <td className="num">
                <button type="button" className="icon-button row-chevron" aria-expanded={isOpen}
                  aria-label={`${isOpen ? "Chiudi i dettagli" : "Dettagli"} · ${name}`}
                  onClick={(click) => { click.stopPropagation(); toggle(); }}>
                  <Icon name="right" />
                </button>
              </td>
            </tr>
            {isOpen ? <tr className="detail-row"><td /><td colSpan={4}>
              <pre className="diag-json">{JSON.stringify(event, null, 2)}</pre>
              <div className="diag-json-actions">
                <button type="button" className="button button-small" onClick={() => void copy(event)}>{copied?.id !== event.id ? "Copia" : copied.ok ? "Copiato" : "Copia non riuscita"}</button>
                {reference && reference !== filters.reference ? <button type="button" className="button button-small"
                  onClick={() => onFilters({ reference, group: null })}>Filtra per riferimento {reference.slice(0, 12)}</button> : null}
              </div>
            </td></tr> : null}
          </tbody>;
        })}
        {!events.length ? <tbody><tr><td colSpan={5} className="muted">Nessun evento con questi filtri. Per raccogliere più dettagli attiva il debug e ripeti l’operazione.</td></tr></tbody> : null}
      </table>
    </div>}
    {pager}
  </section>;
}
