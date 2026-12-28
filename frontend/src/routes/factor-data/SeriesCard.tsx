import { Fragment, useMemo, type KeyboardEvent } from "react";

import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { FREQUENCIES, SERIES_KINDS } from "../../lib/factors";
import { formatDate, formatInteger } from "../../lib/format";
import type { FactorDataOverview, FactorSeries } from "../../types/factors";
import SeriesDetail from "./SeriesDetail";
import { GROUPS, coverage, groupOf, matchesFilter, scaleEnd, scaleTicks, SCALE_START, seriesOrder, shortName, unitText, unitWarning, usageText, usesBySeries, type SeriesFilter } from "./model";

const FILTERS: { value: SeriesFilter; label: string }[] = [
  { value: "all", label: "Tutte" },
  { value: "monetary", label: "Monetarie" },
  { value: "factors", label: "Fattori" },
  { value: "imported", label: "Importate" },
];

/** Le serie salvate, raggruppate per fonte, con il periodo su una scala comune e il dettaglio nella riga. */
export default function SeriesCard({ series, overview, filter, onFilter, open, onToggle, isAdmin, onNewRevision, onDelete }: {
  series: FactorSeries[];
  overview: FactorDataOverview | null;
  filter: SeriesFilter;
  onFilter: (filter: SeriesFilter) => void;
  open: string | null;
  onToggle: (id: string) => void;
  isAdmin: boolean;
  onNewRevision: (series: FactorSeries) => void;
  onDelete: (series: FactorSeries, usedBy: number) => void;
}) {
  const uses = useMemo(() => usesBySeries(overview), [overview]);
  const last = scaleEnd();
  const ticks = scaleTicks(last);
  const shown = series.filter((item) => matchesFilter(item, filter)).sort(seriesOrder);
  const keyToggle = (id: string) => (event: KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onToggle(id); }
  };
  return <Card title="Serie salvate" className="fd-series" aside={<SegmentedControl small ariaLabel="Tipo di serie" value={filter} onChange={(value) => onFilter(value as SeriesFilter)}
    options={FILTERS.map((option) => ({ value: option.value, label: <>{option.label} <span className="tab-count">{series.filter((item) => matchesFilter(item, option.value)).length}</span></> }))} />}>
    <div className="table-wrap"><table className="data-table fd-series-table" aria-label="Serie salvate">
      <colgroup><col className="fd-col-name" /><col className="fd-col-unit" /><col className="fd-col-period" /><col className="fd-col-count" /><col className="fd-col-used" /><col className="fd-col-chev" /></colgroup>
      <thead><tr>
        <th>Serie</th>
        <th>Unità · valuta · frequenza</th>
        <th>Periodo<div className="fd-scale" aria-hidden="true">{ticks.map((year) => <span key={year} style={{ left: `${(year - SCALE_START) / (last - SCALE_START) * 100}%` }}>{year}</span>)}</div></th>
        <th className="num">Valori</th>
        <th>Usata in</th>
        <th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {GROUPS.map((group) => {
          const rows = shown.filter((item) => groupOf(item) === group);
          if (!rows.length) return null;
          return <Fragment key={group}>
            <tr className="group-row"><td colSpan={6}>{group}</td></tr>
            {rows.map((item) => {
              const revision = item.current_revision;
              const isOpen = open === item.id && revision != null;
              const own = uses.get(item.id) ?? [];
              const others = overview?.other_uses[item.id] ?? 0;
              const warning = unitWarning(item);
              const bar = revision ? coverage(revision.start_date, revision.end_date, last) : null;
              return <Fragment key={item.id}>
                <tr className={`${revision ? "clickable-row" : "fd-missing"}${isOpen ? " is-open" : ""}`} data-series={item.id}
                  tabIndex={revision ? 0 : undefined} aria-expanded={revision ? isOpen : undefined}
                  aria-label={revision ? `${isOpen ? "Chiudi" : "Apri"} il dettaglio di ${item.metadata.name}` : undefined}
                  onClick={revision ? () => onToggle(item.id) : undefined} onKeyDown={revision ? keyToggle(item.id) : undefined}>
                  <td><b>{shortName(item)}</b>
                    <span className="sub">{SERIES_KINDS[item.metadata.kind]} · {item.metadata.source}{warning ? <span className="fd-unit-flag"><Icon name="warn" size={11} />{warning}</span> : null}</span></td>
                  <td className="small">{unitText(item)}<span className="sub">{item.metadata.currency} · {FREQUENCIES[item.metadata.frequency].toLowerCase()}</span></td>
                  <td>{revision && bar ? <>
                    <div className="fd-cov"><span style={{ left: `${bar.left}%`, width: `${bar.width}%` }} /></div>
                    <span className="sub figure">{formatDate(revision.start_date)} – {formatDate(revision.end_date)}</span>
                  </> : <span className="small muted">da scaricare dalla fonte</span>}</td>
                  <td className="num">{revision ? <>{formatInteger(revision.observations)}<span className="sub">revisione {revision.version}</span></> : "—"}</td>
                  <td className="small">{usageText(own, others)}</td>
                  <td className="chev-cell">{revision ? <Icon name={isOpen ? "down" : "right"} size={14} /> : null}</td>
                </tr>
                {isOpen ? <tr className="detail-row"><td colSpan={6}>
                  <SeriesDetail series={item} uses={own} others={others} isAdmin={isAdmin}
                    onNewRevision={() => onNewRevision(item)} onDelete={() => onDelete(item, own.length + others)} />
                </td></tr> : null}
              </Fragment>;
            })}
          </Fragment>;
        })}
        {!shown.length ? <tr><td colSpan={6} className="empty-state">{filter === "imported"
          ? "Nessuna serie importata: con Importa CSV aggiungi una serie tua (uno spread, un indice, un fattore)."
          : "Nessuna serie: aggiorna le fonti pubbliche o importa un CSV."}</td></tr> : null}
      </tbody>
    </table></div>
  </Card>;
}
