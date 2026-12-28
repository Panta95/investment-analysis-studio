import { Fragment, useState, type KeyboardEvent } from "react";

import GroupedPositions from "../../components/GroupedPositions";
import SegmentedControl from "../../components/SegmentedControl";
import { DeltaChip, SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { splitIncome } from "../../components/ui/ResultLedger";
import Switch from "../../components/ui/Switch";
import { aggregatePerformance, type GroupedPosition } from "../../lib/equivalents";
import { formatCurrency, formatNumber, formatPercent, formatPrice } from "../../lib/format";
import { instrumentTypeLabel } from "../../lib/labels";
import type { PositionGroup, WeightedPosition } from "../../lib/organization";
import { positionPriceLabel, positionPriceLine } from "../../lib/priceTime";
import type { ComparisonRow, TargetComparison } from "../../types/targetModels";
import type { PortfolioPerformance, PositionPerformance, Transaction } from "../../types/wealth";
import PositionDetail from "./PositionDetail";

type WeightMode = "portfolio" | "category";

/** Peso, obiettivo e mezza banda di una riga, nella scala scelta. */
interface Weight { w: number | null; t: number | null; b: number | null; alone?: boolean; out: boolean }

const OUT = new Set<ComparisonRow["status"]>(["above", "below"]);
const pct = (value: number | null) => formatPercent(value, 1);
const points = (value: number) => `${value >= 0 ? "+" : "−"}${formatNumber(Math.abs(value), 1)} pt`;

/** Mezza banda della riga nella sua base (il portafoglio o la categoria). */
function halfBand(row: ComparisonRow): number | null {
  if (row.band_pp != null) return row.band_pp;
  if (row.lower_pct != null && row.upper_pct != null) return (row.upper_pct - row.lower_pct) / 2;
  return null;
}

/**
 * I pesi di uno strumento sul portafoglio o dentro la sua categoria. Il confronto
 * dà ogni banda sulla sua base: quella del modello a strumenti è sul portafoglio,
 * quella di un obiettivo per categorie sulla categoria. Passando dall'una
 * all'altra si riporta in proporzione all'obiettivo della categoria (±2 pt sul
 * portafoglio dentro una categoria al 70 % sono ±2,9 pt). Fuori banda lo dice il
 * confronto, e non cambia con la vista.
 */
function instrumentWeight(row: WeightedPosition<GroupedPosition>, cmp: ComparisonRow | undefined, mode: WeightMode,
  category: { w: number | null; t: number | null }, alone: boolean): Weight {
  const out = cmp ? OUT.has(cmp.status) : false;
  const absW = cmp?.portfolio_pct ?? row.portfolioPct;
  if (!cmp || cmp.target_pct == null) {
    if (mode === "portfolio") return { w: absW, t: null, b: null, out };
    return { w: alone ? 100 : cmp?.actual_pct ?? row.categoryPct, t: null, b: null, out, alone };
  }
  const onPortfolio = cmp.denominator === "Portafoglio";
  const band = halfBand(cmp);
  const catTarget = category.t;
  if (mode === "portfolio") {
    const share = cmp.target_pct ? (cmp.target_portfolio_pct ?? 0) / cmp.target_pct : null;
    return { w: absW, t: cmp.target_portfolio_pct, b: band == null ? null : onPortfolio ? band : share != null ? band * share : null, out };
  }
  if (alone) return { w: 100, t: 100, b: null, out, alone };
  if (!onPortfolio) return { w: cmp.actual_pct, t: cmp.target_pct, b: band, out };
  const catW = category.w;
  return {
    w: absW != null && catW ? absW / catW * 100 : null,
    t: cmp.target_portfolio_pct != null && catTarget ? cmp.target_portfolio_pct / catTarget * 100 : null,
    b: band != null && catTarget ? band / catTarget * 100 : null,
    out
  };
}

function WeightBar({ weight, scale, showBand }: { weight: Weight; scale: number; showBand: boolean }) {
  const at = (value: number) => `${Math.min(Math.max(value / scale * 100, 0), 100)}%`;
  const { w, t, b } = weight;
  return <div className="wbar" aria-hidden="true"><div className="wbar-track">
    {w != null ? <span className={`wbar-fill${weight.out ? " wbar-out" : ""}`} style={{ width: at(w) }} /> : null}
    {showBand && t != null && b ? <b className="wbar-zone" style={{ left: at(Math.max(t - b, 0)), width: `calc(${at(Math.min(t + b, scale))} - ${at(Math.max(t - b, 0))})` }} /> : null}
    {t != null ? <i className="wbar-tick" style={{ left: at(t) }} /> : null}
  </div></div>;
}

function realized(position: PositionPerformance) {
  const income = splitIncome(position);
  const total = Math.round((position.realized_pnl + income.couponsNet + income.dividends) * 100) / 100;
  const parts = [
    position.realized_pnl ? `vendite ${formatNumber(position.realized_pnl, 2)}` : null,
    income.coupons ? `cedole ${formatNumber(income.coupons, 2)}` : null,
    income.accrued ? `rateo ${formatNumber(-income.accrued, 2)}` : null,
    income.dividends ? `dividendi ${formatNumber(income.dividends, 2)}` : null
  ].filter(Boolean);
  return { total, detail: parts.join(" · ") };
}

/**
 * Le posizioni aperte in una tabella sola, raggruppata per categoria: peso
 * disegnato con tacca sull'obiettivo e banda, risultato per riga e il dettaglio
 * dello strumento in una riga che si apre sotto, una alla volta.
 */
export default function PositionsTable({ performance, comparison, transactions, onRegister, onShowOperations }: {
  performance: PortfolioPerformance;
  comparison: TargetComparison | null;
  transactions: Transaction[];
  onRegister: (cardId: string) => void;
  onShowOperations: (cardId: string) => void;
}) {
  const [mode, setMode] = useState<WeightMode>("portfolio");
  const [showBand, setShowBand] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const hasModel = Boolean(comparison?.model_id);
  const byId = new Map((comparison?.rows ?? []).map((row) => [`${row.kind}:${row.id}`, row]));

  function layout(groups: PositionGroup<GroupedPosition>[], labels: Record<string, string>) {
    const categories = groups.map((group) => {
      const cat = byId.get(`category:${group.id}`);
      const catW = cat?.portfolio_pct ?? group.pct;
      const rows = group.rows.map((row) => byId.get(`instrument:${row.position.card_id}`));
      const sumTargets = rows.reduce((sum, row) => sum + (row?.target_portfolio_pct ?? 0), 0);
      const catT = cat?.target_portfolio_pct ?? (rows.some((row) => row?.target_portfolio_pct != null) ? sumTargets : null);
      const weights = group.rows.map((row, index) => instrumentWeight(row, rows[index], mode, { w: catW, t: catT }, group.count === 1));
      return { group, cat, catW, catT, weights };
    });
    const tops = categories.flatMap(({ weights }) => weights.map((k) => Math.max(k.w ?? 0, (k.t ?? 0) + (showBand ? k.b ?? 0 : 0))));
    const scale = Math.min(Math.max(Math.ceil(Math.max(0, ...tops) / 10) * 10, 10), 100);
    const totals = performance.totals;
    const income = splitIncome(totals);
    const totalRealized = Math.round((totals.realized_pnl + income.couponsNet + income.dividends) * 100) / 100;
    // La liquidità del conto entra nei pesi del modello: una riga sua, perché i pesi
    // tornino a 100 e si veda quanto pesa rispetto al suo obiettivo.
    const cashRow = comparison?.cash_included ? comparison.rows.find((row) => row.is_cash) : undefined;
    const weightSum = categories.reduce((sum, { catW }) => sum + (catW ?? 0), 0);
    return <div className="table-wrap"><table className="data-table positions-table">
      <thead><tr>
        <th>Strumento</th>
        <th className="num">Quantità</th>
        <th className="num">Prezzo<span className="sub">PMC</span></th>
        <th className="num">Controvalore<span className="sub">carico</span></th>
        <th className="wbar-head">{mode === "portfolio" ? "Peso sul portafoglio" : "Peso nella categoria"}<span className="sub">scala 0–{scale} %</span></th>
        <th className="num">{hasModel ? "Peso / obiettivo" : "Peso"}</th>
        <th className="num">Non realizzato</th>
        <th className="num">Realizzato<span className="sub">vendite e proventi</span></th>
        <th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {categories.map(({ group, cat, catW, catT, weights }) => {
          const unrealized = group.rows.some((row) => row.position.unrealized_pnl == null) ? null
            : group.rows.reduce((sum, row) => sum + (row.position.unrealized_pnl ?? 0), 0);
          const drift = catW != null && catT != null ? catW - catT : null;
          const catOut = cat ? OUT.has(cat.status) : false;
          return <Fragment key={group.id}>
            <tr className="group-row">
              <td colSpan={3}>{labels[group.id] ?? group.id}<span className="sub">{group.count} {group.count === 1 ? "strumento" : "strumenti"}{group.partial ? " · valorizzazione parziale" : ""}</span></td>
              <td className="num">{formatCurrency(group.value)}</td>
              <td className="small muted">{mode === "category" ? "pesi qui sotto sul 100 % della categoria" : ""}</td>
              <td className="num">{pct(catW)}{catT != null ? <span className="muted"> / {pct(catT)}</span> : null}
                {drift != null ? <span className={`sub drift${catOut ? " drift-out" : ""}`}>{points(drift)} sul portafoglio{catOut ? " · fuori banda" : ""}</span> : null}</td>
              <td className="num"><SignedFigure value={unrealized} /></td>
              <td /><td />
            </tr>
            {group.rows.map((row, index) => {
              const position = row.position;
              const weight = weights[index];
              const isOpen = open === position.card_id;
              const result = realized(position);
              const toggle = () => setOpen(isOpen ? null : position.card_id);
              const drift = weight.w != null && weight.t != null ? weight.w - weight.t : null;
              const bond = position.instrument_type === "bond";
              return <Fragment key={position.card_id}>
                <tr className={`clickable-row position-row${isOpen ? " is-open" : ""}`} tabIndex={0} aria-expanded={isOpen}
                  data-position={position.card_id} onClick={toggle}
                  onKeyDown={(event: KeyboardEvent) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } }}>
                  <td>
                    <span className="row-name">{position.card_name ?? position.card_id}</span>
                    <span className="sub">
                      {position.members ? `${position.members.length} strumenti equivalenti`
                        : <><span className="type-tag">{instrumentTypeLabel(position.instrument_type)}</span>{position.canonical_symbol ?? position.isin ?? ""}</>}
                      {!position.members && position.price_date ? <span className={position.price_lag_days ? "warn-text" : undefined}
                        title={positionPriceLabel(position)}> · {positionPriceLine(position)}</span> : null}
                      {position.warnings.length ? <span className="warn-text" title={position.warnings.join("\n")}> · {position.warnings.length === 1 ? "1 avviso" : `${position.warnings.length} avvisi`}</span> : null}
                    </span>
                  </td>
                  <td className="num">{position.members ? "—" : `${bond ? "nom. " : ""}${formatNumber(position.quantity, position.quantity % 1 ? 4 : 0)}`}</td>
                  <td className="num">{position.members ? "—" : formatPrice(position.last_price)}<span className="sub">{position.members ? "" : formatPrice(position.avg_price ?? position.avg_cost)}</span></td>
                  <td className="num">{formatCurrency(position.market_value)}<span className="sub">{formatCurrency(position.cost_basis)}</span></td>
                  <td><WeightBar weight={weight} scale={scale} showBand={showBand} /></td>
                  <td className="num">{pct(weight.w)}{weight.t != null ? <span className="muted"> / {pct(weight.t)}</span> : null}
                    <span className={`sub drift${weight.out ? " drift-out" : ""}`}>
                      {weight.alone && weight.t != null ? "unico della categoria"
                        : drift == null ? (hasModel ? "senza obiettivo" : "")
                          : `${points(drift)}${weight.out ? " · fuori banda" : showBand && weight.b ? ` · banda ±${formatNumber(weight.b, 1)}` : ""}`}
                    </span>
                  </td>
                  <td className="num"><SignedFigure value={position.unrealized_pnl} /><span className="sub">{position.unrealized_pnl != null ? <DeltaChip value={position.unrealized_pnl_pct} /> : null}</span></td>
                  <td className="num">{result.total ? <><SignedFigure value={result.total} /><span className="sub">{result.detail}</span></> : <span className="muted">—</span>}</td>
                  <td className="chev-cell"><Icon name={isOpen ? "down" : "right"} size={14} /></td>
                </tr>
                {isOpen ? <tr className="detail-row"><td colSpan={9}>
                  <PositionDetail position={position} portfolioId={performance.portfolio_id} category={labels[group.id] ?? group.id}
                    transactions={transactions} onRegister={onRegister} onShowOperations={onShowOperations} />
                </td></tr> : null}
              </Fragment>;
            })}
          </Fragment>;
        })}
        {cashRow ? <tr className="group-row cash-row">
          <td colSpan={3}>Liquidità del conto<span className="sub">{performance.account_name}</span></td>
          <td className="num">{formatCurrency(cashRow.market_value)}</td>
          <td>{mode === "portfolio" ? <WeightBar weight={{ w: cashRow.portfolio_pct, t: cashRow.target_portfolio_pct, b: null, out: OUT.has(cashRow.status) }} scale={scale} showBand={false} /> : null}</td>
          <td className="num">{pct(cashRow.portfolio_pct)}{cashRow.target_portfolio_pct != null ? <span className="muted"> / {pct(cashRow.target_portfolio_pct)}</span> : null}</td>
          <td /><td /><td />
        </tr> : null}
      </tbody>
      <tfoot><tr>
        <td colSpan={3}>{cashRow ? "Totale con la liquidità" : "Totale strumenti"}</td>
        <td className="num">{formatCurrency(cashRow ? (totals.market_value ?? 0) + (cashRow.market_value ?? 0) : totals.market_value)}<span className="sub">{formatCurrency(totals.cost_basis)}</span></td>
        <td />
        <td className="num">{pct(weightSum + (cashRow?.portfolio_pct ?? 0))}</td>
        <td className="num"><SignedFigure value={totals.unrealized_pnl} /></td>
        <td className="num"><SignedFigure value={totalRealized} /></td>
        <td />
      </tr></tfoot>
    </table></div>;
  }

  const closed = performance.closed_positions;
  return <>
    <Card className="positions-card" title="Posizioni aperte" aside={<>
      <span className="small muted">Peso degli strumenti</span>
      <SegmentedControl small ariaLabel="Peso degli strumenti" value={mode} onChange={(value) => setMode(value as WeightMode)}
        options={[{ value: "portfolio", label: "Sul portafoglio" }, { value: "category", label: "Nella categoria" }]} />
      {hasModel ? <Switch checked={showBand} onChange={setShowBand}>Banda</Switch> : null}
    </>}>
      <GroupedPositions<GroupedPosition> portfolioId={performance.portfolio_id} positions={performance.positions} aggregate={aggregatePerformance}
        editablePositions={[...performance.positions, ...closed.map((p) => ({ ...p, card_name: `${p.card_name ?? p.card_id} · posizione chiusa` }))]} mode="shares"
        renderLayout={({ groups, labels, controls, notices, editor }) => <>
          <div className="weight-legend">
            <span><i className="lg-fill" />Peso</span>
            {hasModel ? <>
              <span><i className="lg-tick" />Obiettivo</span>
              {showBand ? <span><i className="lg-zone" />Banda del modello</span> : null}
              <span><i className="lg-fill lg-out" />Fuori banda</span>
            </> : <span className="muted">Nessun modello obiettivo: sceglilo in Pianificazione.</span>}
            {comparison?.cash_included ? <span className="muted">Pesi su strumenti e liquidità del conto.</span> : null}
            {mode === "category" && hasModel && showBand ? <span className="muted">Banda riportata alla categoria, in proporzione al suo obiettivo.</span> : null}
            <span className="weight-legend-end">{controls}</span>
          </div>
          {notices}
          {editor}
          {groups.length ? layout(groups, labels) : <p className="empty-state">Nessuna posizione aperta. Registra il primo acquisto da Operazioni.</p>}
        </>} />
    </Card>
    <details className="card fold closed-positions">
      <summary><h2>Posizioni chiuse · {closed.length ? closed.length : "nessuna"}</h2></summary>
      <div className="fold-body">
        {closed.length ? <div className="table-wrap"><table className="data-table data-table-compact">
          <thead><tr><th>Strumento</th><th className="num">Realizzato netto</th><th className="num">Cedole e dividendi</th><th className="num">Rateo</th><th className="num">Imposte pagate</th></tr></thead>
          <tbody>{closed.map((position) => <tr key={position.card_id}>
            <td>{position.card_name ?? position.card_id}</td>
            <td className="num"><SignedFigure value={position.realized_pnl} /></td>
            <td className="num">{formatCurrency(position.dividends)}</td>
            <td className="num">{position.accrued_interest ? formatCurrency(position.accrued_interest) : "—"}</td>
            <td className="num">{formatCurrency(position.taxes_paid)}</td>
          </tr>)}</tbody>
        </table></div> : <p className="small muted">Qui finiscono gli strumenti venduti per intero, con il loro realizzato. Le vendite parziali stanno nella colonna Realizzato delle posizioni aperte.</p>}
      </div>
    </details>
  </>;
}
