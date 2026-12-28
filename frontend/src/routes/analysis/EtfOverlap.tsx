import { useMemo, useState } from "react";

import Caveat from "../../components/Caveat";
import SegmentedControl from "../../components/SegmentedControl";
import { HeatTable } from "../../components/ui/Heat";
import Icon from "../../components/ui/Icon";
import { MeasureStrip } from "../../components/ui/Layout";
import { formatDate, formatPercent, plural } from "../../lib/format";
import {
  defaultFilter, describeFilter, effectiveMinFunds, filterHoldings, pairFilter, partialFunds, regionTotals,
  sortHoldings, weightsOf, type FundState, type HoldingsFilter
} from "../../lib/overlap";
import type { EtfOverlapPair, HoldingsComparison } from "../../types/market";

const SHOWN_COMPANIES = 12;

/** Cosa si chiede a ogni ETF: insieme fanno la zona del diagramma di Venn. */
const STATES: Array<{ value: FundState; label: string }> = [
  { value: "in", label: "Contiene" },
  { value: "any", label: "Indifferente" },
  { value: "out", label: "Esclude" }
];

/**
 * Sovrapposizione fra ETF: quanto di ciascuno è fatto di società che stanno anche
 * negli altri, e l'elenco di quelle società per la zona del "diagramma di Venn"
 * scelta (tutte di A, A e B, A senza B, in almeno due...). Il confronto arriva una
 * volta sola con tutte le società: ogni scelta qui si calcola nel browser.
 */
export default function EtfOverlap({ comparison, labels }: { comparison: HoldingsComparison; labels: Record<string, string> }) {
  const etfs = comparison.etfs.filter((etf) => etf.has_holdings);
  const ids = etfs.map((etf) => etf.card_id);
  const nameOf = (id: string) => labels[id] ?? comparison.etfs.find((etf) => etf.card_id === id)?.name ?? id;
  const [filter, setFilter] = useState<HoldingsFilter>(() => defaultFilter(ids));
  const [sortChoice, setSortChoice] = useState<string | null | undefined>(undefined);
  const [all, setAll] = useState(false);

  const pairs = new Map<string, EtfOverlapPair>(comparison.overlaps.flatMap((pair) => [
    [`${pair.card_a_id}|${pair.card_b_id}`, pair], [`${pair.card_b_id}|${pair.card_a_id}`, pair]]));
  /** Quanto pesano, dentro `row`, le società che sono anche in `column`. */
  const sharedWeight = (row: string, column: string) => {
    const pair = pairs.get(`${row}|${column}`);
    if (!pair) return null;
    return pair.card_a_id === row ? pair.shared_weight_a_pct : pair.shared_weight_b_pct;
  };

  const stateOf = (id: string) => filter.states[id] ?? "any";
  const columns = ids.filter((id) => stateOf(id) !== "out");
  const inside = ids.filter((id) => stateOf(id) === "in");
  const counted = columns.length;
  const minFunds = effectiveMinFunds(filter, ids);
  // Si ordina per l'ETF scelto; se non c'è (o è stato escluso), per il primo "Contiene".
  const sortBy = sortChoice !== undefined && (sortChoice === null || columns.includes(sortChoice)) ? sortChoice : inside[0] ?? null;

  const rows = useMemo(() => sortHoldings(filterHoldings(comparison.companies, ids, filter), columns, sortBy),
    [comparison, filter, sortBy, ids.join(","), columns.join(",")]);
  const totals = regionTotals(rows, ids);
  const partial = partialFunds(etfs);
  const partialIds = new Set(partial.map((etf) => etf.card_id));
  const shown = all ? rows : rows.slice(0, SHOWN_COMPANIES);
  const asOf = etfs.map((etf) => (etf.snapshot_as_of ?? etf.snapshot_fetched_at ?? "").slice(0, 10)).filter(Boolean).sort()[0];
  // Con esattamente due "Contiene" vale anche la misura simmetrica di sempre.
  const pairOfInside = inside.length === 2 && minFunds <= 2 ? pairs.get(`${inside[0]}|${inside[1]}`) : undefined;
  const isPairFilter = (a: string, b: string) => inside.length === 2 && inside.includes(a) && inside.includes(b)
    && ids.every((id) => id === a || id === b || stateOf(id) === "any") && minFunds <= 2;

  function update(next: HoldingsFilter) {
    setFilter(next);
    setAll(false);
  }
  function setState(id: string, value: FundState) {
    // Un «Contiene» decide la zona: il minimo di fondi rimasto da «in almeno due»
    // trasformerebbe «tutte di A» in «A e almeno un altro», e «A senza B» in un vuoto.
    update({ states: { ...filter.states, [id]: value }, minFunds: value === "in" ? 1 : filter.minFunds });
  }
  const allStates = (value: FundState) => Object.fromEntries(ids.map((id) => [id, value]));

  if (etfs.length < 2) return <p className="empty-state">
    {comparison.etfs.filter((etf) => !etf.has_holdings).map((etf) => etf.name).join(", ") || "Gli ETF"} non hanno una composizione salvata: aggiornala dalla scheda dello strumento.</p>;

  const weightText = (weight: number) => `${partialIds.size && weight > 0 ? "≥ " : ""}${formatPercent(weight, 1)}`;

  return <>
    <p className="small muted">{asOf ? `Composizioni al ${formatDate(asOf)}` : "Composizioni salvate"} · una copia a leva conta come il suo fondo.</p>
    <div className="cmp-overlap">
      <div>
        <HeatTable label="Quanto di ogni ETF è anche negli altri" keys={ids} labels={Object.fromEntries(ids.map((id) => [id, nameOf(id)]))}
          value={(row, column) => row === column ? null : (sharedWeight(row, column) ?? 0) / 100}
          cell={(row, column) => {
            if (row === column) return "—";
            const pair = pairs.get(`${row}|${column}`);
            return `${pair && !pair.exact ? "≥ " : ""}${formatPercent(sharedWeight(row, column) ?? 0, 0)}`;
          }}
          onCell={(row, column) => update(pairFilter(ids, row, column))}
          cellLabel={(row, column) => `Società di ${nameOf(row)} che sono anche in ${nameOf(column)}`}
          isActive={isPairFilter} />
        <p className="small muted">Ogni casella dice quanto pesano, nell'ETF della riga, le società che sono anche
          nell'ETF della colonna: i due versi di una coppia di solito sono diversi. Clicca una casella per elencarle.</p>
      </div>
      <div className="ovl-filter">
        <h3 className="ovl-heading">Quali società elencare</h3>
        <div className="ovl-funds">
          {ids.map((id) => <div className="ovl-fund" key={id}>
            <span className="ovl-fund-name" title={comparison.etfs.find((etf) => etf.card_id === id)?.name}>{nameOf(id)}</span>
            <SegmentedControl small ariaLabel={`${nameOf(id)}: la società lo contiene, è indifferente o è esclusa`}
              options={STATES} value={stateOf(id)} onChange={(value) => setState(id, value as FundState)} />
          </div>)}
        </div>
        <div className="ovl-shortcuts">
          {/* Il minimo di fondi serve solo se c'è qualcosa da scegliere oltre ai «Contiene». */}
          {counted > Math.max(inside.length, 1) ? <label className="ovl-min select-compact">In almeno
            <select aria-label="In almeno quanti fondi" value={minFunds}
              onChange={(event) => update({ ...filter, minFunds: Number(event.target.value) })}>
              {Array.from({ length: counted }, (_, index) => index + 1).filter((count) => count >= inside.length)
                .map((count) => <option key={count} value={count}>{count}</option>)}
            </select>{minFunds === 1 ? "fondo" : "fondi"}</label> : null}
          <button type="button" className="button button-small" onClick={() => update({ states: allStates("in"), minFunds: 1 })}>In tutti i fondi</button>
          {ids.length >= 3 ? <button type="button" className="button button-small" onClick={() => update({ states: allStates("any"), minFunds: 2 })}>In almeno due</button> : null}
          <button type="button" className="button button-small" onClick={() => update({ states: allStates("any"), minFunds: 1 })}>Tutte le società</button>
        </div>
        <p className="ovl-region"><b>{describeFilter(filter, ids, nameOf)}</b>: {plural(rows.length, "società", "società")}.</p>
        {rows.length ? <MeasureStrip items={[
          ...columns.map((id) => ({
            label: nameOf(id),
            value: weightText(totals[id].weight),
            detail: `del fondo · ${plural(totals[id].count, "società", "società")}`
          })),
          ...(pairOfInside ? [{
            label: "Peso in comune",
            value: `${pairOfInside.exact ? "" : "≥ "}${formatPercent(pairOfInside.overlap_pct, 1)}`,
            detail: "il più basso dei due pesi, sommato"
          }] : [])
        ]} /> : null}
        {partial.length ? <Caveat kind="limit" label="Almeno">
          {partial.map((etf) => `${nameOf(etf.card_id)} (${formatPercent(etf.weight_sum ?? 0, 0)})`).join(", ")}{" "}
          {partial.length === 1 ? "pubblica" : "pubblicano"} solo una parte della composizione: una società può mancare
          solo perché non è elencata, quindi i pesi in comune possono essere più alti di così.
        </Caveat> : null}
      </div>
    </div>
    {rows.length ? <div className="table-wrap ovl-table">
      <table className="data-table data-table-compact">
        <thead><tr>
          <th aria-sort={sortBy === null ? "descending" : undefined}>
            <button type="button" className="ovl-sort" onClick={() => setSortChoice(null)}
              aria-label="Società: ordina per somma dei pesi">Società{sortBy === null ? <Icon name="down" size={12} /> : null}</button>
          </th>
          {columns.map((id) => <th key={id} className="num" aria-sort={sortBy === id ? "descending" : undefined}>
            <button type="button" className="ovl-sort" onClick={() => setSortChoice(id)}
              aria-label={`${nameOf(id)}: ordina per peso in questo ETF`}>{nameOf(id)}{sortBy === id ? <Icon name="down" size={12} /> : null}</button>
          </th>)}
          <th className="num">Presente in</th>
        </tr></thead>
        <tbody>{shown.map((company) => {
          const weights = weightsOf(company);
          return <tr key={company.isin ?? company.name}>
            <td><b>{company.name}</b>{company.sector ? <span className="sub">{company.sector}</span> : null}</td>
            {columns.map((id) => <td key={id} className={id in weights ? "num" : "num muted"}>{id in weights ? formatPercent(weights[id], 2) : "—"}</td>)}
            <td className="num">{plural(columns.filter((id) => id in weights).length, "fondo", "fondi")}</td>
          </tr>;
        })}</tbody>
        <tfoot><tr>
          <th scope="row">Totale</th>
          {columns.map((id) => <td key={id} className="num"><b>{weightText(totals[id].weight)}</b></td>)}
          <td />
        </tr></tfoot>
      </table>
      {rows.length > SHOWN_COMPANIES ? <div className="more-row">
        <span>{all ? "Tutte le" : `Le prime ${SHOWN_COMPANIES} di`} {plural(rows.length, "società", "società")}; il totale le conta tutte.</span>
        <button type="button" className="button button-small" onClick={() => setAll((current) => !current)}>{all ? "Mostra le prime" : "Mostra tutte"}</button>
      </div> : null}
    </div> : <p className="empty-state">Nessuna società in questa zona: togli un «Contiene» o un «Esclude».</p>}
  </>;
}
