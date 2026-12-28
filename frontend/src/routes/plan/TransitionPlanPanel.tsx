import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getTransitionPlan } from "../../api/portfolioStates";
import DecimalField from "../../components/DecimalField";
import TextField from "../../components/TextField";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import WarnStrip from "../../components/ui/WarnStrip";
import { todayIsoDate } from "../../lib/dates";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatPercent } from "../../lib/format";
import { PORTFOLIO_CATEGORIES, categoryLabel } from "../../lib/organization";
import { CADENCES, readAmount, readMonths } from "../../lib/portfolioStates";
import { targetOptions, targetSelection } from "../../lib/targetOptions";
import { useEquivalentChoices, type EquivalentSide } from "../../hooks/useEquivalentChoices";
import type { Cadence, PlanGroup, PlanRequest, PlanRow, PortfolioState, TransitionPlan } from "../../types/portfolioStates";
import type { TargetModel } from "../../types/targetModels";
import { categoryColor } from "../models/model";

const SIDE_LABELS = { buy: "Compra", sell: "Vendi", hold: "Tieni" } as const;

/** I pesi del piano a un decimale, come nel resto della pianificazione. */
const formatWeight = (value: number) => formatPercent(value, 1);

function quantity(value: number | null) {
  return value == null ? "in euro" : formatNumber(value, Number.isInteger(value) ? 0 : 4);
}

/** Un modello di Modelli; uno a quote non ha pesi da inseguire e resta visibile, spento. */
export interface PlanModel { id: string; label: string; usable: boolean }

/**
 * Dallo stato scelto all'obiettivo: cosa vendere, cosa comprare, quando. Vendite e
 * acquisti hanno ciascuno orizzonte e cadenza: di solito si vende subito e si compra
 * a rate. I prezzi sono quelli di oggi, anche per le rate future.
 */
export default function TransitionPlanPanel({ states, targets, models, stateId, onStateChange }: {
  states: PortfolioState[]; targets: TargetModel[]; models: PlanModel[]; stateId: string; onStateChange: (id: string) => void;
}) {
  const options = targetOptions(targets, models.filter(m => m.usable));
  const [modelId, setModelId] = useState(options[0]?.key ?? "");
  const [contribution, setContribution] = useState("0");
  const [startDate, setStartDate] = useState(todayIsoDate());
  const [buyMonths, setBuyMonths] = useState("6");
  const [buyCadence, setBuyCadence] = useState<Cadence>("monthly");
  const [sellMonths, setSellMonths] = useState("0");
  const [sellCadence, setSellCadence] = useState<Cadence>("monthly");
  const [plan, setPlan] = useState<TransitionPlan | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const { lists: choices, choose } = useEquivalentChoices();
  const state = states.find(s => s.id === stateId);
  const revision = state?.revision;

  const firstKey = options[0]?.key ?? "";
  const known = options.some(o => o.key === modelId);
  useEffect(() => { if (!known) setModelId(firstKey); }, [known, firstKey]);
  useEffect(() => {
    if (!stateId || !modelId) { setPlan(null); return; }
    let request: PlanRequest;
    try {
      request = {
        targetModelId: targetSelection(modelId).target_model_id, modelPortfolioId: targetSelection(modelId).model_portfolio_id, contribution: readAmount(contribution || "0", "Versamento"), startDate,
        buys: { months: readMonths(buyMonths, "Acquisti"), cadence: buyCadence },
        sells: { months: readMonths(sellMonths, "Vendite"), cadence: sellCadence },
        buyWith: choices.buyWith, sellWith: choices.sellWith
      };
    } catch (e) { setError(errorMessage(e)); setPlan(null); return; }
    const controller = new AbortController();
    setLoading(true); setError("");
    getTransitionPlan(stateId, request, controller.signal)
      .then(result => setPlan(result))
      .catch(e => { if (!controller.signal.aborted) { setError(errorMessage(e)); setPlan(null); } })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [stateId, revision, modelId, contribution, startDate, buyMonths, buyCadence, sellMonths, sellCadence, choices]);

  if (!options.length) return <Card title="Piano di vendite e acquisti">
    <p className="plan-note">Serve un obiettivo: crealo in <Link to="/models">Modelli</Link>, come obiettivo per categorie o come modello a pesi. Per i titoli di stato da scegliere sul mercato serve un obiettivo, con la voce <strong>Titoli di stato</strong> nell’Obbligazionario.{models.length ? " I modelli a quote non vanno: non hanno pesi da raggiungere." : ""}</p>
  </Card>;

  const groups = (plan?.groups ?? []).filter(g => g.side !== "hold");
  const schedule = (side: "sell" | "buy") => {
    const months = side === "sell" ? sellMonths : buyMonths;
    const cadence = side === "sell" ? sellCadence : buyCadence;
    const label = side === "sell" ? "Vendite" : "Acquisti";
    return <fieldset className="plan-schedule">
      <legend className="label">{label}</legend>
      <TextField label="In quanti mesi" type="number" step="1" name={`${side}-months`} value={months} onChange={side === "sell" ? setSellMonths : setBuyMonths} />
      <label className="field-stack compact-field"><span>Cadenza {side === "sell" ? "delle vendite" : "degli acquisti"}</span>
        <select value={cadence} disabled={months.trim() === "0"} onChange={e => (side === "sell" ? setSellCadence : setBuyCadence)(e.target.value as Cadence)}>
          {CADENCES.map(c => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select></label>
      <p className="plan-field-hint">0 = tutto subito, alla data d’inizio</p>
    </fieldset>;
  };

  return <>
    <Card title="Piano di vendite e acquisti" aside="ricalcolato a ogni modifica, ai prezzi di oggi" className="transition-plan">
      <div className="plan-config">
        <label className="field-stack compact-field"><span>Da</span>
          <select value={stateId} onChange={e => onStateChange(e.target.value)} aria-label="Stato di partenza">
            {states.map(s => <option key={s.id} value={s.id}>Stato del {formatDate(s.as_of)}{s.note ? ` · ${s.note}` : ""}</option>)}
          </select></label>
        <label className="field-stack compact-field"><span>Verso</span>
          <select value={modelId} onChange={e => setModelId(e.target.value)} aria-label="Obiettivo del piano">
            {targets.length ? <optgroup label="Obiettivi">{targets.map(m => <option key={m.id} value={`categories:${m.id}`}>{m.name}</option>)}</optgroup> : null}
            {models.length ? <optgroup label="Modelli a pesi">{models.map(m => <option key={m.id} value={`instruments:${m.id}`} disabled={!m.usable}>{m.usable ? m.label : `${m.label} (a quote: serve un modello a pesi)`}</option>)}</optgroup> : null}
          </select></label>
        <DecimalField label="Versamento aggiuntivo (€)" name="contribution" value={contribution} onChange={setContribution} hint="Si aggiunge alla liquidità dello stato" />
        <TextField label="Inizio del piano" type="date" name="start" value={startDate} onChange={setStartDate} />
        {schedule("sell")}
        {schedule("buy")}
        {groups.map(g => <GroupChoice key={g.id} group={g} onChoose={choose} />)}
      </div>
    </Card>
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    {loading && !plan ? <div className="card empty-chart">Calcolo del piano.</div> : null}
    {plan ? <PlanResult plan={plan} /> : null}
  </>;
}

interface CategoryBlock {
  id: string; label: string; color: string; outside: boolean;
  current: number; currentPct: number; targetPct: number; finalPct: number; rows: PlanRow[];
}

/** Le righe del piano raccolte per categoria, nell'ordine del catalogo; la liquidità
 *  ha una riga sua, e ciò che il target non pesa sta in fondo, "fuori dall'obiettivo". */
function categoryBlocks(plan: TransitionPlan): CategoryBlock[] {
  const total = plan.total || 1;
  const byId = new Map<string, PlanRow[]>();
  for (const row of plan.rows) {
    const id = row.category_id ?? "unclassified";
    byId.set(id, [...(byId.get(id) ?? []), row]);
  }
  const block = (id: string, rows: PlanRow[]): CategoryBlock => {
    const sum = (pick: (r: PlanRow) => number) => rows.reduce((s, r) => s + pick(r), 0);
    const targetPct = sum(r => r.target_pct);
    return {
      id, label: categoryLabel(id), color: categoryColor(id), outside: targetPct < 0.005,
      current: sum(r => r.current_value), currentPct: sum(r => r.current_pct), targetPct, finalPct: sum(r => r.final_pct),
      rows: [...rows].sort((a, b) => Number(b.in_target) - Number(a.in_target) || b.final_value - a.final_value || a.label.localeCompare(b.label))
    };
  };
  const order = [...PORTFOLIO_CATEGORIES.map(c => c.id as string).filter(id => id !== "cash"), "unclassified", ...[...byId.keys()].filter(id => !PORTFOLIO_CATEGORIES.some(c => c.id === id) && id !== "unclassified")];
  const blocks = order.filter(id => byId.has(id)).map(id => block(id, byId.get(id)!));
  const cash = plan.cash_before + plan.contribution;
  const cashBlock: CategoryBlock = {
    id: "cash", label: categoryLabel("cash"), color: categoryColor("cash"), outside: false,
    current: cash + (byId.get("cash") ?? []).reduce((s, r) => s + r.current_value, 0),
    currentPct: cash / total * 100 + (byId.get("cash") ?? []).reduce((s, r) => s + r.current_pct, 0),
    targetPct: (plan.cash_target_pct ?? 0) + (byId.get("cash") ?? []).reduce((s, r) => s + r.target_pct, 0),
    finalPct: plan.cash_after / total * 100 + (byId.get("cash") ?? []).reduce((s, r) => s + r.final_pct, 0),
    rows: byId.get("cash") ?? []
  };
  return [...blocks.filter(b => !b.outside), cashBlock, ...blocks.filter(b => b.outside)];
}

function PlanResult({ plan }: { plan: TransitionPlan }) {
  const negative = plan.min_cash < -0.005;
  const groupNames = new Map((plan.groups ?? []).map(g => [g.id, g.name]));
  const blocks = categoryBlocks(plan);
  const scale = Math.max(10, ...blocks.flatMap(b => [b.currentPct, b.targetPct, b.finalPct])) * 1.08;
  const at = (pct: number) => `${Math.min(100, Math.max(0, pct / scale * 100))}%`;
  const cashTarget = blocks.find(b => b.id === "cash")?.targetPct ?? 0;
  const maxCash = Math.max(plan.cash_before + plan.contribution, ...plan.steps.map(s => s.cash_after), 0.01);
  const schedule = (months: number) => months ? `in ${months} ${months === 1 ? "mese" : "mesi"}` : "subito";
  return <>
    <MeasureStrip items={[
      { label: "Da dividere", value: formatCurrency(plan.total),
        detail: `strumenti ${formatCurrency(plan.instruments_value)} + liquidità ${formatCurrency(plan.cash_before)}${plan.contribution ? ` + versamento ${formatCurrency(plan.contribution)}` : ""}` },
      { label: "Da vendere", value: <span className={plan.total_sell ? "loss" : undefined}>{formatCurrency(plan.total_sell)}</span>, detail: plan.total_sell ? schedule(plan.sells.months) : "niente da vendere" },
      { label: "Da comprare", value: <span className={plan.total_buy ? "gain" : undefined}>{formatCurrency(plan.total_buy)}</span>, detail: plan.total_buy ? schedule(plan.buys.months) : "niente da comprare" },
      { label: "Liquidità a fine piano", value: formatCurrency(plan.cash_after),
        detail: negative ? <span className="warn-text">scende a {formatCurrency(plan.min_cash)} il {formatDate(plan.min_cash_date)}</span>
          : `${formatPercent(plan.total ? plan.cash_after / plan.total * 100 : 0, 1)} contro il ${formatPercent(cashTarget, 1)} dell’obiettivo` }
    ]} />
    <WarnStrip items={plan.warnings} />

    <Card title={`Dallo stato all’obiettivo · ${plan.model_name}`} flush className="plan-rows-card"
      aside={<span className="weight-legend"><span><i className="lg-fill plan-lg-now" />peso oggi</span><span><i className="lg-tick" />obiettivo</span></span>}>
      <div className="table-wrap"><table className="data-table plan-rows">
        <thead><tr>
          <th>Categoria e strumento</th><th className="num">Oggi</th><th className="num">Peso</th><th>Verso l’obiettivo</th><th className="num">Obiettivo</th>
          <th>Operazione</th><th className="num">Quantità</th><th className="num">Controvalore</th><th className="num">Alla fine</th>
        </tr></thead>
        <tbody>{blocks.map(b => <Fragment key={b.id}>
          <tr className="group-row">
            <td><span className="plan-cat"><i style={{ background: b.color }} />{b.outside ? `Fuori dall’obiettivo · ${b.label}` : b.label}</span></td>
            <td className="num">{formatCurrency(b.current)}</td>
            <td className="num">{formatWeight(b.currentPct)}</td>
            <td><div className="wbar" role="img" aria-label={`${b.label}: oggi ${formatWeight(b.currentPct)}, obiettivo ${formatWeight(b.targetPct)}`}>
              <div className="wbar-track"><span className="wbar-fill plan-wbar-now" style={{ width: at(b.currentPct) }} />
                {!b.outside ? <i className="wbar-tick" style={{ left: at(b.targetPct) }} /> : null}</div></div></td>
            <td className="num">{b.outside ? "—" : formatWeight(b.targetPct)}</td>
            <td /><td /><td />
            <td className="num">{formatWeight(b.finalPct)}</td>
          </tr>
          {b.rows.map(row => <PlanRowView key={row.card_id} row={row} group={row.group_id ? groupNames.get(row.group_id) : undefined} />)}
        </Fragment>)}</tbody>
      </table></div>
    </Card>

    <Card title="Calendario" aside={plan.steps.length ? `${plan.steps.length} ${plan.steps.length === 1 ? "data" : "date"} · liquidità dopo ogni data` : undefined}>
      {plan.steps.length ? <ol className="plan-timeline">
        {plan.steps.map((step, i) => <li key={step.index} className="tl-row">
          <div className="tl-when"><b>{formatDate(step.date)}</b><small>{i === 0 ? "prima rata" : `rata ${step.index}`}</small></div>
          <div className="tl-rail" aria-hidden="true" />
          <div className="tl-orders">{step.orders.map(order => <span key={`${order.side}-${order.card_id}`} className="order-chip">
            <span className={`plan-act plan-act-${order.side}`}>{SIDE_LABELS[order.side]}</span>{order.label}
            {order.quantity != null ? <span className="figure">{quantity(order.quantity)}</span> : null}
            <span className="muted">·</span><b className="figure">{formatCurrency(order.amount)}</b>
          </span>)}</div>
          <div className={`tl-after${step.cash_after < -0.005 ? " is-negative" : ""}`}>
            <b className="figure">{formatCurrency(step.cash_after)}</b><small>liquidità dopo</small>
            <div className="cash-line"><span style={{ width: `${Math.max(0, Math.min(100, step.cash_after / maxCash * 100))}%` }} /></div>
          </div>
        </li>)}
      </ol> : <p className="plan-note">Lo stato è già sull’obiettivo: non c’è niente da fare.</p>}
      <p className="plan-note">Quantità a unità intere (le obbligazioni al lotto minimo, se la scheda lo indica) e controvalori ai prezzi di oggi: alle date future i prezzi saranno diversi. Quando le operazioni sono fatte, scrivi un nuovo stato e ricalcola da lì.</p>
    </Card>
  </>;
}

/** Il gruppo si pesa come una posizione; qui si sceglie su quale membro operare. */
function GroupChoice({ group, onChoose }: { group: PlanGroup; onChoose: (side: EquivalentSide, groupId: string, cardId: string | null) => void }) {
  const members = group.card_ids.map((id, i) => ({ id, name: group.card_names[i] ?? id }));
  if (group.side === "buy") {
    return <label className="field-stack compact-field plan-wide"><span>{group.name} · strumento da comprare</span>
      <select value={group.buy_card_id ?? ""} onChange={e => onChoose("buy", group.id, e.target.value)}>
        {members.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select></label>;
  }
  return <label className="field-stack compact-field plan-wide"><span>{group.name} · vendi prima da</span>
    <select value={group.sell_card_id ?? ""} onChange={e => onChoose("sell", group.id, e.target.value || null)}>
      <option value="">In proporzione fra i membri</option>
      {members.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
    </select></label>;
}

function PlanRowView({ row, group }: { row: PlanRow; group?: string }) {
  const held = row.current_value > 0.005;
  return <tr className="plan-row">
    <td className="plan-indent">{row.is_placeholder ? <span className="row-name">{row.label}</span> : <Link className="row-name" to={`/instruments/${row.card_id}`}>{row.label}</Link>}
      {row.is_placeholder ? <span className="sub">da scegliere sul mercato</span> : row.isin ? <span className="sub">{row.isin}</span> : null}
      {group ? <span className="sub">equivalenti: {group}</span> : null}</td>
    <td className="num">{held ? formatCurrency(row.current_value) : "—"}{row.current_quantity ? <span className="sub">{quantity(row.current_quantity)}</span> : null}</td>
    <td className="num">{held ? formatWeight(row.current_pct) : "—"}</td>
    <td />
    <td className="num">{row.in_target ? <span className="muted">{formatWeight(row.target_pct)}</span> : null}</td>
    <td><span className={`plan-act plan-act-${row.side}`}>{row.full_exit ? "Vendi tutto" : SIDE_LABELS[row.side]}</span></td>
    <td className="num">{row.side === "hold" ? "" : quantity(row.quantity)}</td>
    <td className="num">{row.side === "hold" ? "" : formatCurrency(row.trade_value)}
      {Math.abs(row.residual) >= 0.01 ? <span className="sub">resto {formatCurrency(row.residual)}</span> : null}</td>
    <td className="num">{formatWeight(row.final_pct)}{row.final_quantity != null ? <span className="sub">{quantity(row.final_quantity)}</span> : null}</td>
  </tr>;
}
