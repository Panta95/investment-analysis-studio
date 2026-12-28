import { Fragment, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import NewTargetPanel from "../models/NewTargetPanel";
import { TargetOptionGroups } from "./InvestPanel";
import { formatCurrency, formatNumber, formatPercent } from "../../lib/format";
import type { TargetOption } from "../../lib/targetOptions";
import { LEVERAGED_ID, type ComparisonRow, type TargetComparison } from "../../types/targetModels";

const STATES: Record<ComparisonRow["status"], string> = {
  below: "sotto banda", within: "in banda", above: "sopra banda", no_band: "banda non impostata",
  no_target: "senza obiettivo specifico", unavailable: "non valutabile", mismatch: "categoria incompatibile"
};
const OUT = new Set<ComparisonRow["status"]>(["above", "below"]);
const pct = (value: number | null | undefined) => formatPercent(value, 1);
/** Senza obiettivo la colonna non si applica: un trattino, non un dato mancante. */
const target = (value: number | null | undefined) => value == null ? "—" : pct(value);
const points = (value: number) => `${value >= 0 ? "+" : "−"}${formatNumber(Math.abs(value), 1)} pt`;

function halfBand(row: ComparisonRow): number | null {
  if (row.band_pp != null) return row.band_pp;
  if (row.lower_pct != null && row.upper_pct != null) return (row.upper_pct - row.lower_pct) / 2;
  return null;
}

/** Lo scostamento disegnato attorno allo zero, con la banda come zona; ambra fuori banda. */
function Diverge({ row, scale }: { row: ComparisonRow; scale: number }) {
  if (row.drift_pp == null) return <span className="drift">{STATES[row.status]}</span>;
  const band = halfBand(row);
  const out = OUT.has(row.status);
  const width = Math.min(Math.abs(row.drift_pp) / scale * 50, 50);
  const basis = row.denominator !== "Portafoglio" ? ` su ${row.denominator}` : "";
  return <div className="diverge-cell">
    <div className="diverge" aria-hidden="true">
      {band ? <span className="diverge-band" style={{ left: `${50 - Math.min(band / scale * 50, 50)}%`, width: `${Math.min(band / scale * 100, 100)}%` }} /> : null}
      <span className={out ? "diverge-out" : "diverge-in"} style={{ left: `${row.drift_pp >= 0 ? 50 : 50 - width}%`, width: `${width}%` }} />
    </div>
    <span className={`drift${out ? " drift-out" : ""}`}>
      {points(row.drift_pp)}{basis} · {out ? "fuori banda" : band ? `banda ±${formatNumber(band, 1)}` : "senza banda"}
    </span>
  </div>;
}

function toTarget(row: ComparisonRow) {
  if (row.delta_value == null || Math.abs(row.delta_value) < 0.5) return <span className="muted">—</span>;
  return <span className={row.delta_value > 0 ? "gain" : "loss"}>{row.delta_value > 0 ? "compra" : "vendi"} {formatCurrency(Math.abs(row.delta_value))}</span>;
}

/**
 * Il modello che il portafoglio insegue: si sceglie e si modifica solo qui.
 * Sotto, il confronto per categoria: peso, obiettivo, scostamento attorno alla
 * banda e quanto comprare o vendere per tornare all'obiettivo.
 */
export default function ModelPanel({ portfolio, comparison, loading, error, options, modelKey, saving, onSelect, onRetry }: {
  /** Il portafoglio: un obiettivo nuovo parte dalle sue posizioni e gli si collega. */
  portfolio: { id: string; name: string };
  comparison: TargetComparison | null;
  loading: boolean;
  error: string;
  options: TargetOption[];
  modelKey: string;
  saving: boolean;
  onSelect: (key: string) => void;
  onRetry: () => void;
}) {
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const createButton = useRef<HTMLButtonElement>(null);
  const rows = comparison?.rows ?? [];
  const categories = rows.filter((row) => row.kind === "category");
  const instruments = rows.filter((row) => row.kind === "instrument");
  const inside = (id: string) => instruments.filter((row) => row.category_id === id);
  const shown = categories.filter((row) => row.market_value || (row.target_portfolio_pct ?? 0) > 0 || inside(row.id).length);
  const loose = instruments.filter((row) => !row.category_id || !categories.some((category) => category.id === row.category_id));
  const out = rows.filter((row) => OUT.has(row.status)).length;
  const scale = Math.max(2, ...rows.map((row) => Math.max(Math.abs(row.drift_pp ?? 0), halfBand(row) ?? 0) * 1.2));
  const modelLink = comparison?.model_id ? (comparison.model_kind === "categories" ? `/models/targets/${comparison.model_id}` : `/models/${comparison.model_id}`) : null;

  return <section className="card model-panel portfolio-weights" aria-label="Modello obiettivo" aria-busy={loading || saving}>
    <div className="card-head">
      <h2>Modello obiettivo</h2>
      <div className="card-aside">
        <label className="select-compact">
          <span className="sr-only">Modello obiettivo</span>
          <select aria-label="Modello obiettivo del portafoglio" value={modelKey} disabled={saving || loading || creating} onChange={(event) => onSelect(event.target.value)}>
            <option value="">Nessun modello</option>
            <TargetOptionGroups options={options} />
          </select>
        </label>
        <button ref={createButton} type="button" className="button button-quiet" disabled={creating || saving} onClick={() => setCreating(true)}>Nuovo obiettivo</button>
        {modelLink ? <Link to={modelLink} className="button button-quiet">Modifica modello</Link> : null}
      </div>
    </div>
    {creating ? <NewTargetPanel link={portfolio} onClose={() => { setCreating(false); requestAnimationFrame(() => createButton.current?.focus()); }}
      onStart={(start) => navigate("/models/targets/new", { state: { start } })} /> : null}
    {error ? <p className="error-banner" role="alert">{error} <button type="button" className="secondary-button" onClick={onRetry}>Riprova confronto</button></p> : null}
    {loading && !comparison ? <p className="empty-state" role="status">Aggiornamento pesi…</p> : null}
    {comparison ? <>
      {comparison.model_id ? <p className="small weights-state-summary">
        <b>{comparison.model_name}</b> · {out ? `${out} ${out === 1 ? "obiettivo fuori banda" : "obiettivi fuori banda"}`
          : rows.some((row) => ["unavailable", "mismatch"].includes(row.status)) ? "confronto da completare"
            : rows.some((row) => row.status === "within") ? "nessun superamento delle bande" : "nessuna banda impostata"}
        {" · "}{comparison.cash_included ? `pesi su strumenti e liquidità (${formatCurrency(comparison.cash_value ?? 0)})` : "pesi sui soli strumenti"}
        {comparison.complete ? "" : " · valorizzazione parziale"}
      </p> : <p className="empty-state">{options.length
        ? "Scegli il modello che questo portafoglio insegue: vedrai di quanto se ne è allontanato e cosa comprare per tornarci."
        : "Nessun modello disponibile: crea un obiettivo qui, o un modello a pesi nella pagina Modelli."}</p>}
      {comparison.warnings.map((warning) => <p className="small warn-text" key={warning}>{warning}</p>)}
      {comparison.measure === "exposure" ? <p className="small muted">
        Categorie in esposizione: esposizione <b>{pct(comparison.exposure_pct)}</b>{comparison.target_exposure_pct != null ? <> (obiettivo {pct(comparison.target_exposure_pct)})</> : null}
        {" "}· finanziamento implicito <b>{pct(comparison.financing_pct)}</b>{comparison.target_financing_pct != null ? <> (obiettivo {pct(comparison.target_financing_pct)})</> : null}
        {comparison.exposure_pct != null ? <> · leva <b>{formatNumber(comparison.exposure_pct / 100, 2)}×</b></> : null}.
      </p> : null}
      {comparison.model_id && rows.length ? <div className="table-wrap"><table className="data-table plan-table">
        <thead><tr>
          <th>Strumento</th><th className="num">Controvalore</th><th className="num">Peso ora</th><th className="num">Obiettivo</th>
          <th>Scostamento <span className="sub-inline">· zona = banda</span></th><th className="num">Per tornare all'obiettivo</th>
        </tr></thead>
        <tbody>
          {shown.map((category) => <Fragment key={category.id}>
            <tr className="group-row">
              <td>{category.label}{category.free_pct != null ? <span className="sub">quota libera {pct(category.free_pct)}</span> : null}</td>
              <td className="num">{formatCurrency(category.market_value)}</td>
              <td className="num">{pct(category.portfolio_pct)}</td>
              <td className="num">{target(category.target_portfolio_pct)}</td>
              <td><Diverge row={category} scale={scale} /></td>
              <td className="num">{toTarget(category)}</td>
            </tr>
            {inside(category.id).map((row) => <PlanRow key={row.id} row={row} scale={scale} exposure={comparison.measure === "exposure" && category.id !== LEVERAGED_ID} />)}
          </Fragment>)}
          {loose.map((row) => <PlanRow key={row.id} row={row} scale={scale} exposure={false} />)}
        </tbody>
      </table></div> : null}
      {comparison.model_id ? <details className="fold">
        <summary><h3>Come si legge</h3></summary>
        <div className="fold-body small muted">
          Le categorie sono misurate sul portafoglio; gli strumenti di un obiettivo sulla loro categoria
          (lo dice lo scostamento, "su Azionario"), quelli di un modello a strumenti sul portafoglio. La zona grigia è la
          banda del modello: fuori, lo scostamento diventa ambra. Se la banda ha sia una parte assoluta sia una relativa
          vale la più stretta. "Per tornare all'obiettivo" è la distanza in euro, non un ordine: gli ordini veri, con
          quantità e commissioni, li calcola "Investi la liquidità" qui sotto.
        </div>
      </details> : null}
    </> : null}
  </section>;
}

function PlanRow({ row, scale, exposure }: { row: ComparisonRow; scale: number; exposure: boolean }) {
  return <tr>
    <td className="plan-indent">
      {row.is_group || row.is_cash ? <span className="row-name">{row.label}</span>
        : <Link className="row-name" to={`/instruments/${row.id}`}>{row.label}</Link>}
      <span className="sub">{row.is_group ? `strumenti equivalenti: ${row.members?.join(" · ")}` : row.partial ? "valorizzazione parziale" : exposure ? "nella parte senza leva" : ""}</span>
      {row.warning ? <span className="sub warn-text">{row.warning}</span> : null}
    </td>
    <td className="num">{formatCurrency(row.market_value)}</td>
    <td className="num">{pct(row.portfolio_pct)}</td>
    <td className="num">{target(row.target_portfolio_pct)}</td>
    <td><Diverge row={row} scale={scale} /></td>
    <td className="num">{toTarget(row)}</td>
  </tr>;
}
