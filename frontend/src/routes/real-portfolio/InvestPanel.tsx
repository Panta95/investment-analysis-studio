import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { getPortfolioEntryPlan, getPortfolioRebalance, type EquivalentChoiceLists } from "../../api/portfolios";
import SegmentedControl from "../../components/SegmentedControl";
import { Card, MeasureStrip, type Measure } from "../../components/ui/Layout";
import { useHistoryVersion } from "../../history/HistoryProvider";
import { useAsyncResource } from "../../hooks/useAsyncResource";
import type { EquivalentSide } from "../../hooks/useEquivalentChoices";
import { formatCurrency, formatDate, formatNumber, formatPercent, formatTime } from "../../lib/format";
import type { TargetOption } from "../../lib/targetOptions";
import type { EquivalentOption, PlannedTrade, PortfolioEntryPlan, PortfolioRebalance, PricesAsOf, RebalanceRow } from "../../types/wealth";

/** I modelli a pesi selezionabili come obiettivo. */
export interface ModelOption {
  id: string;
  label: string;
}

/** Le opzioni del modello obiettivo, divise per tipo. */
export function TargetOptionGroups({ options }: { options: TargetOption[] }) {
  const categories = options.filter((option) => option.kind === "categories");
  const instruments = options.filter((option) => option.kind === "instruments");
  return <>
    {categories.length ? <optgroup label="Obiettivi">
      {categories.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
    </optgroup> : null}
    {instruments.length ? <optgroup label="Modelli a strumenti">
      {instruments.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
    </optgroup> : null}
  </>;
}

type How = "now" | "plan" | "pac";
const BANDS = [0, 1, 2, 5];
const NO_CHOICES: EquivalentChoiceLists = { buyWith: [], sellWith: [] };

function positive(text: string): number {
  const parsed = Number(text.replace(/\./g, "").replace(",", "."));
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

/**
 * Investi la liquidità: una somma sola (proposta: la liquidità oltre la sua
 * quota nel modello), investita tutta subito, in più rate o come rata del PAC.
 * Al posto di "Scostamento dal modello" e "Piano di ingresso": i due calcoli
 * restano quelli del backend, cambia solo che si sceglie qui come investire.
 */
export default function InvestPanel({ portfolioId, modelKey, cash, proposed, pacAmount, onPacAmountChange, onRegister,
  choices = NO_CHOICES, onChoose, pricesAsOf }: {
  portfolioId: string;
  /** A che prezzi è valorizzato il portafoglio: gli ordini usano gli stessi. */
  pricesAsOf?: PricesAsOf | null;
  modelKey: string;
  /** Il saldo del conto collegato, se c'è. */
  cash: number | null;
  /** La somma proposta: la liquidità oltre la sua quota nel modello. */
  proposed: number;
  pacAmount?: number | null;
  onPacAmountChange: (value: number | null) => void;
  onRegister: (trade: PlannedTrade) => void;
  choices?: EquivalentChoiceLists;
  onChoose?: (side: EquivalentSide, groupId: string, cardId: string | null) => void;
}) {
  const [how, setHow] = useState<How>(pacAmount ? "pac" : "now");
  const [amountText, setAmountText] = useState(() => String(Math.floor(pacAmount && pacAmount > 0 ? pacAmount : proposed)));
  const [sells, setSells] = useState<"buy_only" | "full">("buy_only");
  const categoriesModel = modelKey.startsWith("categories:");
  const [band, setBand] = useState(categoriesModel ? "model" : "0");
  const [instalmentsText, setInstalmentsText] = useState("6");
  const [monthsText, setMonthsText] = useState("6");
  const amount = useMemo(() => positive(amountText), [amountText]);
  const instalments = Math.round(positive(instalmentsText));
  const months = Math.round(positive(monthsText));
  const version = useHistoryVersion();

  const now = useAsyncResource(
    modelKey && how !== "plan"
      ? () => getPortfolioRebalance(portfolioId, amount, how === "pac" ? "buy_only" : sells,
        band === "model" ? 0 : Number(band), how === "pac", band === "model" && how !== "pac", choices)
      : null,
    [portfolioId, modelKey, how, amount, sells, band, choices, version], { clearOnError: true });
  const plan = useAsyncResource(
    modelKey && how === "plan" && amount > 0 && instalments >= 1
      ? () => getPortfolioEntryPlan(portfolioId, amount, instalments, months || instalments, choices.buyWith)
      : null,
    [portfolioId, modelKey, how, amount, instalments, months, choices, version], { clearOnError: true });

  if (!modelKey) return <Card title="Investi la liquidità">
    <p className="empty-state">Scegli prima un modello obiettivo, qui sopra: senza un portafoglio da raggiungere non c'è un modo giusto di investire.</p>
  </Card>;

  const result = how === "plan" ? plan : now;
  return <Card title="Investi la liquidità" className="invest-panel" aside={cash != null
    ? <span className="small muted">Liquidità sul conto <b className="figure">{formatCurrency(cash)}</b></span> : null}>
    <div className="invest-grid">
      <form className="invest-form" onSubmit={(event) => event.preventDefault()} aria-label="Come investire">
        <label className="field-stack">
          <span>{how === "pac" ? "La rata del mese" : "Quanto investire"}</span>
          <input className="figure" inputMode="decimal" value={amountText} onChange={(event) => setAmountText(event.target.value)} aria-label={how === "pac" ? "La rata del mese" : "Quanto investire"} />
          <small>{how === "pac"
            ? pacAmount && pacAmount > 0 && amount === pacAmount ? <>La tua rata, ricordata sul portafoglio.</>
              : amount > 0 ? <button type="button" className="link-action" onClick={() => onPacAmountChange(amount)}>Ricorda {formatCurrency(amount)} come rata</button>
                : "Scrivi la rata: potrai ricordarla."
            : <>Proposto: <button type="button" className="link-action" onClick={() => setAmountText(String(Math.floor(proposed)))}>{formatCurrency(proposed)}</button>, la liquidità oltre la sua quota nel modello.</>}</small>
        </label>
        <div className="field-stack">
          <span>Come</span>
          <SegmentedControl ariaLabel="Come investire" value={how} onChange={(value) => {
            setHow(value as How);
            if (value === "pac" && pacAmount && pacAmount > 0) setAmountText(String(pacAmount));
          }} options={[{ value: "now", label: "Tutto subito" }, { value: "plan", label: "In più rate" }, { value: "pac", label: "Rata del PAC" }]} />
          <small>{how === "pac" ? "Solo acquisti, a quote intere: il resto si somma alla rata del mese prossimo." : how === "plan" ? "Il piano è in euro: i prezzi dei giorni futuri non si conoscono." : `Ordini da eseguire oggi, ai prezzi ${pricesAsOf ? pricesWhen(pricesAsOf) : "correnti"}: controllali prima di eseguire.`}</small>
        </div>
        {how === "plan" ? <div className="invest-pair">
          <label className="field-stack"><span>Rate</span><input className="figure" inputMode="numeric" aria-label="In quanti acquisti" value={instalmentsText} onChange={(event) => setInstalmentsText(event.target.value)} /></label>
          <label className="field-stack"><span>In mesi</span><input className="figure" inputMode="numeric" aria-label="In quanti mesi" value={monthsText} onChange={(event) => setMonthsText(event.target.value)} /></label>
        </div> : null}
        {how === "now" ? <>
          <div className="field-stack">
            <span>Vendite</span>
            <SegmentedControl small ariaLabel="Vendite" value={sells} onChange={(value) => setSells(value as "buy_only" | "full")}
              options={[{ value: "buy_only", label: "Solo acquisti" }, { value: "full", label: "Anche vendite" }]} />
            <small>{sells === "buy_only" ? "Niente plusvalenze da tassare: si compra di più ciò che è sotto peso." : "Si vende anche ciò che è sopra peso: può realizzare plusvalenze."}</small>
          </div>
          <div className="field-stack">
            <span>Banda</span>
            <SegmentedControl small ariaLabel="Banda di tolleranza" value={band} onChange={setBand}
              options={[...(categoriesModel ? [{ value: "model", label: "Del modello" }] : []), ...BANDS.map((value) => ({ value: String(value), label: value ? `${value} %` : "Nessuna" }))]} />
            <small>Sotto la banda non si tocca niente: inseguire l'obiettivo al decimale costa più di quanto renda.</small>
          </div>
        </> : null}
      </form>
      <div className="invest-out">
        {result.error ? <div className="error-banner">{result.error}</div> : null}
        {result.loading && !result.data ? <p className="empty-state" role="status">Calcolo…</p> : null}
        {how !== "plan" && now.data ? <NowResult plan={now.data} onRegister={onRegister} onChoose={onChoose} /> : null}
        {how === "plan" && plan.data ? <PlanResult plan={plan.data} /> : null}
        <HowToRead notes={result.data?.notes ?? []} />
      </div>
    </div>
  </Card>;
}

function NowResult({ plan, onRegister, onChoose }: {
  plan: PortfolioRebalance;
  onRegister: (trade: PlannedTrade) => void;
  onChoose?: (side: EquivalentSide, groupId: string, cardId: string | null) => void;
}) {
  const after = (row: RebalanceRow) => plan.future_total_value > 0 ? (row.current_value + row.delta_value) / plan.future_total_value * 100 : null;
  const driftAfter = Math.max(0, ...plan.rows.filter((row) => row.in_model || row.is_cash).map((row) => Math.abs((after(row) ?? 0) - row.target_weight_pct)));
  const items: Measure[] = [
    { label: plan.whole_quantities ? "Realmente investito" : "Da comprare", value: formatCurrency(plan.whole_quantities ? plan.invested : plan.total_buy),
      detail: plan.mode === "full" ? `da vendere ${formatCurrency(Math.abs(plan.total_sell))}` : "niente vendite" },
    { label: "Commissioni", value: formatCurrency(plan.total_commission), detail: plan.contribution > 0 && plan.total_commission > 0 ? `${formatPercent(plan.total_commission / plan.contribution * 100)} della somma` : "stimate dall'intermediario" },
    { label: "Resta in cassa", value: formatCurrency(plan.cash_after ?? plan.residual_cash), detail: plan.cash_after != null ? "liquidità del conto dopo" : "quote intere" },
    { label: "Scostamento", value: <>{formatPercent(plan.max_drift_pct, 1)} → {formatPercent(driftAfter, 1)}</>, detail: "il più lontano, ora e dopo" }
  ];
  const actionable = plan.rows.filter((row) => !row.is_cash && (Math.abs(row.delta_value) >= 0.01 || row.is_group));
  return <>
    <MeasureStrip items={items} className="invest-stats" />
    {plan.model_bands ? <p className="small muted">{!plan.model_has_bands ? "Il modello non ha bande: si riallinea all'obiettivo senza innesco."
      : plan.outside_band.length ? `Fuori dalla banda del modello: ${plan.outside_band.join(", ")}.` : "Tutto dentro le bande del modello."}</p> : null}
    {plan.within_band && !plan.contribution ? <p className="small muted">Il portafoglio è dentro la banda: non c'è niente da fare.</p> : null}
    {plan.warnings.map((warning) => <p className="small warn-text" key={warning}>{warning}</p>)}
    {actionable.length ? <div className="table-wrap"><table className="data-table data-table-compact orders-table">
      <thead><tr><th>Strumento</th><th>Ordine</th><th className="num">Quantità</th><th className="num">Commissione</th><th className="num">Peso dopo</th><th aria-hidden="true" /></tr></thead>
      <tbody>{actionable.map((row) => {
        const legs = row.legs ?? [];
        const trade: PlannedTrade | null = row.is_group ? (legs.length === 1 ? legs[0] : null) : row;
        return <Fragment key={row.card_id}>
          <tr>
            <td><span className="row-name">{row.card_name ?? row.card_id}</span>
              {!row.in_model ? <span className="sub">fuori dal modello</span> : null}
              {row.residual > 0.005 ? <span className="sub">restano {formatCurrency(row.residual)}: quote intere</span> : null}
              {row.is_group ? <GroupChoice row={row} onChoose={onChoose} /> : null}
            </td>
            <td className={row.delta_value > 0 ? "gain" : "loss"}>{Math.abs(row.delta_value) < 0.01 ? "—" : `${row.delta_value > 0 ? "compra" : "vendi"} ${formatCurrency(Math.abs(row.delta_value))}`}</td>
            <td className="num">{row.suggested_quantity != null ? formatNumber(Math.abs(row.suggested_quantity), 4) : "—"}</td>
            <td className={`num${row.fee_incidence_pct != null && row.fee_incidence_pct > 1 ? " warn-text" : ""}`}>{row.commission > 0 ? formatCurrency(row.commission) : "—"}</td>
            <td className="num">{formatPercent(after(row), 1)} <span className="muted">/ {formatPercent(row.target_weight_pct, 1)}</span></td>
            <td>{trade && Math.abs(row.delta_value) >= 0.01 && legs.length <= 1 ? <RegisterButton trade={trade} onRegister={onRegister} /> : null}</td>
          </tr>
          {legs.length > 1 ? legs.map((leg) => <tr key={`${row.card_id}:${leg.card_id}`} className="rebalance-leg">
            <td className="plan-indent"><span className="sub">↳ {leg.card_name ?? leg.card_id}{leg.unrealized_gain_pct != null ? ` · ${gainLabel(leg.unrealized_gain_pct)}` : ""}</span></td>
            <td>{leg.delta_value > 0 ? "compra" : "vendi"} {formatCurrency(Math.abs(leg.delta_value))}</td>
            <td className="num">{leg.suggested_quantity != null ? formatNumber(Math.abs(leg.suggested_quantity), 4) : "—"}</td>
            <td className="num">{leg.commission > 0 ? formatCurrency(leg.commission) : "—"}</td>
            <td />
            <td>{Math.abs(leg.delta_value) >= 0.01 ? <RegisterButton trade={leg} onRegister={onRegister} /> : null}</td>
          </tr>) : null}
        </Fragment>;
      })}</tbody>
    </table></div> : <p className="empty-state">Nessun ordine da fare con questa somma.</p>}
  </>;
}

/** Le spiegazioni lunghe, chiuse: le regole fisse e le note del calcolo. */
function HowToRead({ notes }: { notes: string[] }) {
  return <details className="fold">
    <summary><h3>Come si legge</h3></summary>
    <div className="fold-body small muted invest-notes">
      <p>"Registra" apre la nuova operazione già compilata: prima di salvare, correggi il prezzo con quello dell'eseguito.
        Il piano a rate è in euro e non in quantità, perché i prezzi dei giorni futuri non si conoscono.</p>
      {notes.map((note) => <p key={note}>{note}</p>)}
    </div>
  </details>;
}

function PlanResult({ plan }: { plan: PortfolioEntryPlan }) {
  return <>
    <MeasureStrip className="invest-stats" items={[
      { label: "Ogni rata", value: formatCurrency(plan.steps[0]?.amount ?? 0), detail: `${plan.instalments} rate in ${plan.months} mesi` },
      { label: "Commissioni", value: formatCurrency(plan.total_commission), detail: plan.total_commission > 0 ? `${formatCurrency(plan.single_purchase_commission)} in una volta sola` : "stimate dall'intermediario" },
      { label: "Resta in cassa", value: formatCurrency(plan.cash_after), detail: plan.cash_target != null ? `obiettivo ${formatCurrency(plan.cash_target)}` : "a fine piano" },
      { label: "Scostamento", value: <>{formatPercent(plan.max_drift_pct, 1)} → {formatPercent(plan.final_drift_pct, 1)}</>, detail: "ora e a fine piano" }
    ]} />
    {plan.warnings.map((warning) => <p className="small warn-text" key={warning}>{warning}</p>)}
    {plan.overweight?.length ? <p className="small muted">Per arrivare all'obiettivo servirebbe vendere {plan.overweight.map((item) => `${item.card_name ?? item.card_id} ${formatCurrency(item.excess_value)}`).join(", ")}: il piano non vende.</p> : null}
    <div className="table-wrap"><table className="data-table data-table-compact schedule-table">
      <thead><tr><th>Quando</th><th className="num">Rata</th><th>Che cosa comprare</th><th className="num">Commissione</th><th className="num">Scostamento dopo</th></tr></thead>
      <tbody>{plan.steps.map((step) => <tr key={step.index}>
        <td>{formatDate(step.date)}<span className="sub">rata {step.index}</span></td>
        <td className="num">{formatCurrency(step.amount)}</td>
        <td>{step.buys.length ? step.buys.map((buy) => <div key={buy.card_id}>{buy.card_name ?? buy.card_id}{buy.buy_card_name ? ` · compra ${buy.buy_card_name}` : ""} <b className="figure">{formatCurrency(buy.amount)}</b></div>) : <span className="muted">—</span>}</td>
        <td className="num">{formatCurrency(step.commission)}</td>
        <td className="num">{formatPercent(step.max_drift_pct_after, 1)}</td>
      </tr>)}</tbody>
    </table></div>
  </>;
}

function RegisterButton({ trade, onRegister }: { trade: PlannedTrade; onRegister: (trade: PlannedTrade) => void }) {
  return <button className="button button-small" type="button" title="Apre la nuova operazione già compilata: il prezzo di esecuzione resta da confermare"
    onClick={() => onRegister(trade)}>{trade.delta_value > 0 ? "Registra acquisto" : "Registra vendita"}</button>;
}

const gainLabel = (pct: number) => pct < 0 ? `in perdita del ${formatPercent(-pct)}` : `plusvalenza latente ${formatPercent(pct)}`;

const BUY_REASONS: Record<string, string> = {
  last_purchase: "proposto: l'ultimo acquistato",
  largest: "proposto: il più posseduto",
  first: "proposto: il primo del gruppo"
};

function buyDetail(member: EquivalentOption) {
  if (member.last_bought) return ` · ultimo acquisto ${formatDate(member.last_bought)}`;
  return member.held_value > 0 ? ` · posseduto ${formatCurrency(member.held_value)}` : " · non posseduto";
}

/** Un gruppo di equivalenti si riallinea come una posizione, ma si esegue su uno strumento: qui si sceglie quale. */
function GroupChoice({ row, onChoose }: { row: RebalanceRow; onChoose?: (side: EquivalentSide, groupId: string, cardId: string | null) => void }) {
  const members = row.members ?? [];
  const names = <span className="sub">Strumenti equivalenti: {members.map((m) => m.card_name ?? m.card_id).join(" · ")} · <Link to="/models/equivalents">gestisci</Link></span>;
  if (!onChoose || Math.abs(row.delta_value) < 0.01) return names;
  if (row.delta_value > 0) return <>{names}
    <label className="field-stack compact-field"><span>Strumento da comprare</span>
      <select aria-label={`Strumento da comprare · ${row.card_name}`} value={row.buy_card_id ?? ""} onChange={(event) => onChoose("buy", row.card_id, event.target.value)}>
        {members.map((m) => <option key={m.card_id} value={m.card_id}>{m.card_name ?? m.card_id}{buyDetail(m)}</option>)}
      </select></label>
    {row.buy_reason && row.buy_reason !== "chosen" ? <span className="sub">{BUY_REASONS[row.buy_reason]}</span> : null}
  </>;
  const held = members.filter((m) => m.held_value > 0);
  return <>{names}
    <label className="field-stack compact-field"><span>Vendi prima da</span>
      <select aria-label={`Vendi prima da · ${row.card_name}`} value={row.sell_card_id ?? ""} onChange={(event) => onChoose("sell", row.card_id, event.target.value || null)}>
        <option value="">Automatico (meno tassato prima)</option>
        {held.map((m) => <option key={m.card_id} value={m.card_id}>{m.card_name ?? m.card_id}{m.unrealized_gain_pct != null ? ` · ${gainLabel(m.unrealized_gain_pct)}` : ""}</option>)}
      </select></label>
  </>;
}

/** "del 05/11/2026", "di oggi 15:42", "dal 03/11 al 05/11/2026": di quando sono i prezzi degli ordini. */
function pricesWhen(asOf: PricesAsOf): string {
  const latest = formatDate(asOf.latest_date);
  const time = asOf.live_count && asOf.latest_time && !asOf.latest_is_read_time ? ` ${formatTime(asOf.latest_time)}` : "";
  if (asOf.oldest_date < asOf.latest_date) return `dal ${formatDate(asOf.oldest_date)} al ${latest}${time}`;
  return `del ${latest}${time}`;
}
