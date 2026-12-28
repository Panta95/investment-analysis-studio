import { Fragment, useEffect, useRef, type ReactNode } from "react";

import type { ImportOrderGroup, ImportRow } from "../../api/brokerImports";
import Icon from "../../components/ui/Icon";
import { Pill } from "../../components/ui/Pill";
import { formatCurrency, formatDate, formatSignedCurrency, plural, signOf } from "../../lib/format";
import { chronological } from "../../lib/importOrder";
import { transactionTypeLabel } from "../../lib/labels";
import {
  actionable, closed, FILTER_GROUPS, formatExecutionNumber, groupsByRow, matchesFilter, needsWork, rowCash, rowReason, rowSource, STATUS,
} from "./model";
import RowDetail from "./RowDetail";
import type { BrokerImportState } from "./useBrokerImport";

const COLUMNS = 9;

/**
 * Le righe della bozza in tabella, dalla più vecchia alla più recente come
 * verranno registrate. Filtri a pillole con i contatori; le contabili dello
 * stesso ordine stanno sotto una riga che le somma con un solo comando; il
 * dettaglio si apre al clic, una riga alla volta.
 */
export default function RowsCard({ state }: { state: BrokerImportState }) {
  const { preview, filter, selected, openRow, busy, dirty, stale } = state;
  const table = useRef<HTMLTableElement>(null);
  // La riga appena aperta da fuori (dopo un'aggregazione) si porta in vista.
  useEffect(() => {
    if (!openRow) return;
    table.current?.querySelector(`[data-row-id="${openRow}"]`)?.scrollIntoView({ block: "nearest" });
  }, [openRow, preview]);
  if (!preview) return null;

  const groups = groupsByRow(preview);
  const shown = chronological(preview.rows).filter((row) => matchesFilter(row, filter));
  const ready = preview.rows.filter(actionable);
  const seen = new Set<ImportOrderGroup>();
  const locked = busy || dirty;

  function toggleSelected(row: ImportRow, checked: boolean) {
    state.setSelected((old) => { const next = new Set(old); if (checked) next.add(row.id); else next.delete(row.id); return next; });
  }

  return <section className="card import-rows-card" aria-label="Righe della bozza">
    <div className="import-toolbar">
      <div className="import-filters" role="group" aria-label="Filtra le righe">
        {FILTER_GROUPS.map((group, index) => <Fragment key={index}>
          {index ? <span className="import-filters-sep" aria-hidden="true" /> : null}
          {/* «Ignorate» compare solo quando ce ne sono: è una scelta del portafoglio. */}
          {group.filter((item) => item.key !== "ignored" || preview.rows.some((row) => row.status === "ignored")).map((item) => <button key={item.key} type="button" aria-pressed={filter === item.key}
            onClick={() => void state.chooseFilter(item.key)}>
            {item.label} <b>{preview.rows.filter((row) => matchesFilter(row, item.key)).length}</b>
          </button>)}
        </Fragment>)}
      </div>
      <div className="import-toolbar-end">
        {/* Un clic al posto di uno per ordine: ognuno resta un'operazione sua. */}
        {state.summable.length ? <button type="button" className="button button-small" disabled={locked || stale}
          title="Somma le contabili di ogni ordine nella sua operazione, come «Aggrega in un’operazione» su ciascuno"
          onClick={() => void state.aggregateAll()}><Icon name="merge" size={12} />Aggrega tutti gli ordini <b>{state.summable.length}</b></button> : null}
        <button type="button" className="button button-small" disabled={locked || !ready.length}
          onClick={() => state.setSelected(new Set(ready.map((row) => row.id)))}>Seleziona le pronte</button>
        <button type="button" className="button button-small button-quiet" disabled={locked} title="Rilegge la bozza contro il registro di oggi"
          onClick={() => void state.reload()}><Icon name="refresh" size={12} />Ricontrolla</button>
      </div>
    </div>
    <div className="table-wrap">
      <table className="data-table import-table" ref={table}>
        <thead><tr>
          <th className="import-check"><span className="sr-only">Selezione</span></th>
          <th>Data</th><th>Operazione</th><th className="num">Quantità</th><th className="num">Prezzo</th>
          <th className="num">Liquidità</th><th>Fonte</th><th>Stato</th><th aria-label="Dettaglio" />
        </tr></thead>
        {shown.map((row) => {
          const group = groups.get(row.id);
          // La riga dell'ordine sta sopra la prima delle sue contabili che si vede.
          const header = group && !seen.has(group) ? group : null;
          if (header) seen.add(header);
          return <Fragment key={row.id}>
            {header ? <OrderHeader group={header} disabled={locked || stale} onAggregate={() => void state.aggregate(header)} /> : null}
            <ImportRowBody row={row} batchId={preview.id} inOrder={Boolean(group)} open={openRow === row.id} checked={selected.has(row.id)}
              disabled={locked} onToggle={() => void state.toggleRow(row.id)} onSelect={(checked) => toggleSelected(row, checked)}>
              <RowDetail row={row} group={group} state={state} />
            </ImportRowBody>
          </Fragment>;
        })}
        {!shown.length ? <tbody><tr><td colSpan={COLUMNS} className="empty-state">
          {filter === "work" && !preview.rows.some(needsWork)
            ? "Nessuna operazione da lavorare. Le righe registrate, unite o escluse si vedono con i filtri."
            : "Nessuna riga con questo filtro."}
        </td></tr></tbody> : null}
      </table>
    </div>
    <p className="small muted import-table-note">Dalla più vecchia alla più recente, nell’ordine in cui verranno registrate. Le righe non selezionate restano in bozza; la registrazione si annulla in un colpo dalla Cronologia.</p>
  </section>;
}

/** La riga che riunisce le contabili di un ordine: la somma e il comando che la fa. */
function OrderHeader({ group, disabled, onAggregate }: { group: ImportOrderGroup; disabled: boolean; onAggregate: () => void }) {
  const summary = group.summary;
  return <tbody className="import-order" data-order={group.broker_order}><tr>
    <td />
    <td colSpan={COLUMNS - 3}>
      <span className="import-order-mark"><Icon name="merge" size={12} /></span><b>Ordine {group.broker_order} · {plural(summary?.parts ?? group.row_ids.length, "contabile", "contabili")}</b>
      {summary
        ? <> dello stesso titolo, tipo e giorno{summary.target_id ? ", compresa la tranche già registrata" : ""}: quantità <b className="figure">{formatExecutionNumber(summary.quantity)}</b>, prezzo medio <b className="figure">{formatExecutionNumber(summary.price)}</b>, totale <b className="figure">{formatCurrency(summary.total)}</b></>
        : <span className="import-errors"> · {group.error}</span>}
    </td>
    <td className="num" colSpan={2}>
      <button type="button" className="button button-small" disabled={disabled || !summary} onClick={onAggregate}>
        {summary?.target_id ? "Aggiungi all’operazione registrata" : "Aggrega in un’operazione"}
      </button>
    </td>
  </tr></tbody>;
}

/** Una riga della bozza e, se aperta, il suo dettaglio: un <tbody> per riga. */
function ImportRowBody({ row, batchId, inOrder, open, checked, disabled, onToggle, onSelect, children }: {
  row: ImportRow; batchId: string; inOrder: boolean; open: boolean; checked: boolean; disabled: boolean;
  onToggle: () => void; onSelect: (checked: boolean) => void; children: ReactNode;
}) {
  const status = STATUS[row.status];
  const cash = rowCash(row);
  const reason = rowReason(row, batchId);
  const type = row.payload.type ?? row.source.type;
  const date = row.payload.trade_date ?? row.source.trade_date;
  const name = row.source.name || "Documento da verificare";
  const toggleLabel = open ? "Chiudi dettagli" : closed(row) ? "Vedi i dettagli" : "Controlla / completa";
  return <tbody className="import-row" data-status={row.status} data-row-id={row.id}>
    <tr className={`clickable-row${open ? " is-open" : ""}${inOrder ? " in-order" : ""}`}
      onClick={(event) => {
        // Selezionare un testo (l'ISIN, il nome) non apre né chiude la riga.
        if (window.getSelection()?.toString()) return;
        if (!(event.target as HTMLElement).closest("input, button, a, label")) onToggle();
      }}>
      <td className="import-check">
        <input type="checkbox" aria-label={`Seleziona ${name}${date ? ` del ${formatDate(date)}` : ""}`} checked={checked}
          disabled={!actionable(row) || disabled} onChange={(event) => onSelect(event.target.checked)} />
      </td>
      <td className="figure">{date ? formatDate(date) : "—"}</td>
      <td className="import-op">
        <span className={`import-op-type op-${type}`}><i />{type ? transactionTypeLabel(type, row.instrument_type) : "Movimento"}</span>
        <span className="row-name">{name}</span>
        <span className="sub">{row.source.isin}</span>
      </td>
      <td className="num">{formatExecutionNumber(row.payload.quantity ?? row.source.quantity)}</td>
      <td className="num">{type === "dividend"
        ? row.payload.amount != null ? <>{formatCurrency(row.payload.amount, (row.source.currency || "EUR").toUpperCase())}<span className="sub">lordo</span></> : "—"
        : formatExecutionNumber(row.payload.price)}</td>
      <td className={`num${cash.estimated || closed(row) ? " muted" : ` ${signOf(cash.value)}`}`}>
        {row.status === "excluded" || cash.value == null ? "—" : formatSignedCurrency(cash.value, cash.currency)}
        {row.status === "integration" ? <span className="sub">solo la differenza</span> : cash.estimated && cash.value != null && row.status !== "excluded" ? <span className="sub">dal documento</span> : null}
      </td>
      <td><span className="import-src">{rowSource(row)}</span></td>
      <td className="import-state"><Pill tone={status.tone}>{status.label}</Pill>{reason ? <span className="sub">{reason}</span> : null}</td>
      <td className="num">
        <button type="button" className="icon-button import-toggle" aria-expanded={open} aria-label={toggleLabel} title={toggleLabel} onClick={onToggle}>
          <Icon name={open ? "down" : "right"} size={14} />
        </button>
      </td>
    </tr>
    {open ? <tr className="detail-row"><td colSpan={COLUMNS}>{children}</td></tr> : null}
  </tbody>;
}
