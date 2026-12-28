import { useEffect, useMemo, useRef, useState } from "react";

import { getFactorSeries } from "../../api/factors";
import { TimeChart } from "../../components/charts/TimeChart";
import Icon from "../../components/ui/Icon";
import { Pill } from "../../components/ui/Pill";
import { HEDGING, SERIES_KINDS, SERIES_UNITS } from "../../lib/factors";
import { downloadJson } from "../../lib/downloads";
import { errorMessage, formatDate, formatInteger, plural } from "../../lib/format";
import type { FactorSeries, FactorSeriesDetail, FactorSeriesUse } from "../../types/factors";
import { readValue, thin, usesOfRevision } from "./model";

/** Il dettaglio sotto la riga: che cos'è, il grafico della revisione scelta, le revisioni con chi le usa. */
export default function SeriesDetail({ series, uses, others, isAdmin, onNewRevision, onDelete }: {
  series: FactorSeries;
  uses: FactorSeriesUse[];
  others: number;
  isAdmin: boolean;
  onNewRevision: () => void;
  onDelete: () => void;
}) {
  const [revisionId, setRevisionId] = useState<string | undefined>(undefined);
  const [detail, setDetail] = useState<FactorSeriesDetail | null>(null);
  const [error, setError] = useState("");
  const ticket = useRef(0);
  const currentId = series.current_revision?.id ?? null;

  useEffect(() => {
    const current = ++ticket.current;
    setError("");
    getFactorSeries(series.id, revisionId)
      .then((result) => { if (current === ticket.current) setDetail(result); })
      .catch((cause) => { if (current === ticket.current) setError(errorMessage(cause)); });
  }, [series.id, revisionId, currentId]);

  const shown = detail?.current_revision ?? null;
  const points = useMemo(() => thin((detail?.observations ?? []).filter((p) => p.value != null)), [detail]);
  const dates = points.map((p) => p.date);
  const values = points.map((p) => p.value);
  const meta = detail?.metadata ?? series.metadata;
  const stored = detail?.stored_unit ?? series.stored_unit;
  const usedBy = uses.length + others;
  const deletable = series.provider === "csv";

  return <div className="fd-detail">
    <div className="card fd-detail-facts">
      <dl className="facts">
        <div><dt>Definizione</dt><dd>{SERIES_KINDS[meta.kind]}</dd></div>
        <div><dt>Fonte</dt><dd>{meta.source_url ? <a href={meta.source_url} target="_blank" rel="noreferrer">{meta.source}</a> : meta.source}<small>{series.provider === "csv" ? "file CSV" : "fonte pubblica"}</small></dd></div>
        <div><dt>Unità</dt><dd>{SERIES_UNITS[meta.unit]}{meta.unit !== stored ? <small>salvata come {SERIES_UNITS[stored].toLowerCase()}</small> : null}</dd></div>
        <div><dt>Valuta e copertura</dt><dd>{meta.currency}{meta.quotation_currency ? ` · quotata in ${meta.quotation_currency}` : ""}<small>copertura del cambio: {HEDGING[meta.hedging].toLowerCase()}{meta.hedge_currency ? ` in ${meta.hedge_currency}` : ""}</small></dd></div>
        {shown ? <div><dt>Periodo</dt><dd>{formatDate(shown.start_date)} – {formatDate(shown.end_date)}<small>{plural(shown.observations, "valore", "valori")}, {shown.missing ? plural(shown.missing, "mancante", "mancanti") : "nessun mancante"}</small></dd></div> : null}
      </dl>
      {meta.notes ? <p className="note">{meta.notes}</p> : null}
      <div className="fd-detail-actions">
        <button type="button" className="button button-small" disabled={!detail} onClick={() => detail && downloadJson(detail, `serie-${detail.id}-v${detail.current_revision?.version ?? ""}.json`)}>
          <Icon name="download" size={12} />Esporta JSON</button>
        {isAdmin && series.provider === "csv" ? <button type="button" className="button button-small" onClick={onNewRevision}>Nuova revisione da CSV</button> : null}
        {isAdmin && deletable ? <button type="button" className="button button-small button-danger" disabled={usedBy > 0} onClick={onDelete}
          title={usedBy ? `È usata in ${plural(usedBy, "configurazione", "configurazioni")}: toglila da lì prima di eliminarla` : undefined}>Elimina</button> : null}
      </div>
    </div>
    <div className="card fd-detail-chart">
      <div className="card-head"><h2>Andamento</h2>
        <div className="card-aside">{detail && detail.revisions.length > 1
          ? <label className="fd-revision-pick"><span>Revisione</span><select aria-label="Revisione visualizzata" value={shown?.id ?? ""} onChange={(event) => setRevisionId(event.target.value)}>
            {detail.revisions.map((r) => <option key={r.id} value={r.id}>{r.version}{r.id === currentId ? " · corrente" : ""}</option>)}
          </select></label>
          : null}</div></div>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {points.length > 1
        ? <TimeChart dates={dates} label={`Andamento di ${meta.name}`} height={180}
          format={(value) => readValue(value, stored)}
          series={[{ key: "value", values, color: "var(--measured)", width: 1.5 }]}
          readout={(index) => <><span className="figure">{formatDate(dates[index])}</span><span>valore salvato <b className="figure">{readValue(values[index] ?? null, stored)}</b></span></>} />
        : <p className="small muted">{detail ? "Troppo pochi valori per un grafico." : "Caricamento…"}</p>}
      {detail ? <table className="data-table data-table-compact fd-revisions" aria-label="Revisioni">
        <thead><tr><th>Revisione</th><th>Salvata</th><th className="num">Valori</th><th>Usata da</th></tr></thead>
        <tbody>{detail.revisions.map((r) => {
          const readers = usesOfRevision(uses, r.id, currentId);
          return <tr key={r.id} className={detail.revisions.length > 1 && r.id === shown?.id ? "fd-revision-shown" : undefined}>
            <td><b>{r.version}</b>{r.id === currentId ? <> <Pill tone="measured">corrente</Pill></> : null}</td>
            <td className="small figure">{formatDate(r.created_at.slice(0, 10))}</td>
            <td className="num">{formatInteger(r.observations)}</td>
            <td className="small">{readers.length ? readers.map((reader, index) => <span key={reader.name}>{index ? ", " : ""}{reader.name}{reader.fixed ? <span className="muted"> (fissata)</span> : null}</span>) : <span className="muted">—</span>}</td>
          </tr>;
        })}</tbody>
      </table> : null}
      <p className="note">Una configurazione salvata resta sulla revisione con cui è stata calcolata; senza revisione fissata legge la corrente.{others ? ` Altri utenti la usano in ${plural(others, "configurazione", "configurazioni")}.` : ""}</p>
    </div>
  </div>;
}
