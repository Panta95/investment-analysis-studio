import { Link } from "react-router-dom";

import LineChart from "../../components/charts/LineChart";
import { SignedFigure } from "../../components/ui/Figure";
import { Card } from "../../components/ui/Layout";
import { formatDate, formatPercent, formatWeight } from "../../lib/format";
import type { ModelBacktest } from "../../types/portfolio";
import CategoryBar from "./CategoryBar";

/** Un peso come lo si legge in una legenda: "40 %", "7,5 %". */
export const shortWeight = (value: number) => formatPercent(value, Math.abs(value - Math.round(value)) < 0.05 ? 0 : 1);

export interface WeightPart { key: string; label: string; value: number; color: string; detail?: string }

function Legend({ parts }: { parts: WeightPart[] }) {
  return <div className="legend">
    {parts.map((part) => <span key={part.key}>
      <i className="legend-dot" style={{ background: part.color }} />{part.label}
      <b className="figure">{shortWeight(part.value)}</b>
    </span>)}
  </div>;
}

/**
 * I pesi del modello disegnati: per un modello per strumenti la barra degli
 * strumenti e sotto quella per categoria; per uno per categorie la barra delle
 * categorie e gli strumenti sul portafoglio. Seguono la bozza mentre si scrive.
 */
export function WeightsCard({ aside, instruments, categories, byCategories }: {
  aside: string;
  instruments: WeightPart[];
  categories: WeightPart[];
  byCategories: boolean;
}) {
  return <Card title="Pesi" aside={<span className="small muted">{aside}</span>} className="model-weights">
    {byCategories ? <>
      <CategoryBar label="Categorie del modello" parts={categories} />
      <Legend parts={categories} />
      <span className="label">Strumenti sul portafoglio</span>
      {instruments.length ? <div className="bar-list" role="list" aria-label="Strumenti sul portafoglio">
        {instruments.map((item) => <div key={item.key} className="bar-row" role="listitem">
          <span>{item.label}{item.detail ? <span className="muted small"> {item.detail}</span> : null}</span>
          <span className="figure">{formatWeight(item.value)}</span>
          <span className="track"><span style={{ width: `${Math.min(item.value, 100)}%`, background: item.color }} /></span>
        </div>)}
      </div> : <p className="empty-state">Nessuno strumento con peso.</p>}
    </> : <>
      {instruments.length ? <>
        <CategoryBar label="Strumenti del modello" parts={instruments} />
        <Legend parts={instruments} />
      </> : <p className="empty-state">Aggiungi gli strumenti qui sotto.</p>}
      {categories.length ? <>
        <span className="label">Per categoria</span>
        <CategoryBar label="Categorie del modello" parts={categories} thin />
        <Legend parts={categories} />
      </> : null}
    </>}
  </Card>;
}

/**
 * Come sarebbe andato il modello salvato negli ultimi cinque anni, ricostruito
 * con i prezzi: rendimento annuo, volatilità, massimo ribasso e la serie in
 * base 100. È la stessa serie dell'Analisi.
 */
export function BacktestCard({ backtest, error, dirty, modelId }: {
  backtest: ModelBacktest | null;
  error: string;
  dirty: boolean;
  modelId: string;
}) {
  const years = backtest ? Math.round(backtest.years) : 5;
  const partial = backtest && backtest.years < backtest.requested_years - 0.1;
  const rows = backtest?.series.map((point) => ({ date: point.date, value: point.value })) ?? [];
  return <Card title="Come sarebbe andato" className="model-backtest"
    aside={<span className="small muted">{backtest
      ? partial ? `dal ${formatDate(backtest.start_date)}, la storia comune dei suoi strumenti` : `ultimi ${years} anni, ricostruito con i prezzi`
      : "ultimi 5 anni, ricostruito con i prezzi"}</span>}>
    {backtest ? <>
      <dl className="backtest-figures">
        <div><dt className="label">Rendimento annuo</dt>
          <dd><SignedFigure value={backtest.annual_return_pct ?? backtest.total_return_pct} kind="percent" decimals={1} size="lg" /></dd>
          {backtest.annual_return_pct == null ? <dd className="small muted">nel periodo, meno di un anno</dd> : null}</div>
        <div><dt className="label">Volatilità</dt><dd className="figure">{formatPercent(backtest.volatility_pct, 1)}</dd></div>
        <div><dt className="label">Massimo ribasso</dt>
          <dd className="figure loss">{formatPercent(backtest.max_drawdown_pct, 1)}</dd>
          {backtest.max_drawdown_date ? <dd className="small muted">nel {backtest.max_drawdown_date.slice(0, 4)}</dd> : null}</div>
      </dl>
      <LineChart data={rows} symbols={["value"]} labels={{ value: "Modello, base 100" }} colors={{ value: "var(--chart-1)" }} yAnchor={100} />
      {dirty ? <p className="small warn-text">Ricostruito con il modello salvato: le modifiche non salvate non contano.</p> : null}
      <Link className="link-action small" to={`/analysis?portfolio=${encodeURIComponent(modelId)}`}>Confronta in Analisi con i tuoi portafogli</Link>
    </> : <>
      {/* Lo stesso impianto del risultato, così il suo arrivo non sposta la pagina. */}
      <dl className="backtest-figures" aria-hidden="true">
        {["Rendimento annuo", "Volatilità", "Massimo ribasso"].map((label, index) => <div key={label}>
          <dt className="label">{label}</dt>
          <dd><span className={`figure muted${index ? "" : " figure-lg"}`}>—</span></dd>
          {index === 2 ? <dd className="small muted">&nbsp;</dd> : null}</div>)}
      </dl>
      <div className="svg-chart backtest-waiting"><p className="empty-state">{error || "Ricostruzione in corso…"}</p></div>
      <span className="link-action small backtest-waiting-link" aria-hidden="true">Confronta in Analisi con i tuoi portafogli</span>
    </>}
  </Card>;
}
