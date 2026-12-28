import { useState } from "react";
import { Link } from "react-router-dom";

import SegmentedControl from "../../components/SegmentedControl";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { formatCurrency, formatNumber, formatPercent } from "../../lib/format";
import type { CategoryDraft } from "../../lib/targetModels";
import { bandReadings } from "./target";
import type { WatchedPortfolio } from "./useTargetDraft";

const pct = (value: number) => formatPercent(value, 1);
const band = (value: number) => formatNumber(value, value % 1 ? 1 : 0);

/**
 * Dove sei rispetto all'obiettivo: per ogni categoria la tacca dell'obiettivo,
 * la fascia della banda e il pallino del peso di oggi del portafoglio (ambra se
 * fuori), su una scala dichiarata. Segue la bozza: cambiare un peso o una banda
 * sposta tacca e fascia subito.
 */
export default function TargetPosition({ portfolios, categories, shown, dirty, creating }: {
  portfolios: WatchedPortfolio[];
  categories: CategoryDraft[];
  shown: string[];
  dirty: boolean;
  creating: boolean;
}) {
  const [picked, setPicked] = useState<string | null>(null);
  if (!portfolios.length) {
    return <Card title="Dove sei rispetto all'obiettivo" className="target-position">
      <p className="empty-state">{creating
        ? "Si vede quando l'obiettivo è collegato a un portafoglio, dalla sua Pianificazione."
        : "Nessun portafoglio collegato: l'obiettivo si sceglie nella Pianificazione di un portafoglio reale, e qui vedrai come ci sta."}</p>
    </Card>;
  }
  const portfolio = portfolios.find((item) => item.id === picked) ?? portfolios[0];
  const readings = bandReadings(categories, shown, portfolio.comparison);
  const out = readings.filter((reading) => reading.out).length;
  const top = Math.max(20, ...readings.flatMap((reading) => [reading.weight + (reading.band ?? 0), reading.now ?? 0]));
  const scale = Math.min(100, Math.ceil(top / 20) * 20);
  const at = (value: number) => `${Math.min(Math.max(value, 0), scale) / scale * 100}%`;
  const steps = Array.from({ length: scale / 20 + 1 }, (_, index) => index * 20);
  const value = portfolio.comparison?.total_market_value;

  return <Card title="Dove sei rispetto all'obiettivo" className="target-position" aside={<>
    {portfolios.length > 1 ? <SegmentedControl small ariaLabel="Portafoglio da confrontare" value={portfolio.id} onChange={setPicked}
      options={portfolios.map((item) => ({ value: item.id, label: item.name }))} /> : null}
    <span className="cat-label"><i className="legend-dot" style={{ background: portfolio.color }} />{portfolio.name}{value != null ? <> · <span className="figure">{formatCurrency(value)}</span></> : null}</span>
    {portfolio.comparison ? out ? <Pill tone="estimate">{out} fuori banda</Pill>
      : readings.some((reading) => reading.band != null) ? <Pill tone="measured">in banda</Pill> : <Pill tone="neutral">senza bande</Pill> : null}
  </>}>
    {portfolio.error ? <p className="error-banner">{portfolio.error}</p> : null}
    <div className="target-bands" role="list" aria-label={`Categorie di ${portfolio.name} rispetto all'obiettivo`}>
      {readings.map((reading) => {
        const low = reading.band == null ? null : Math.max(0, reading.weight - reading.band);
        const high = reading.band == null ? null : Math.min(100, reading.weight + reading.band);
        return <div className="target-band-row" role="listitem" key={reading.id}>
          <b>{reading.label}</b>
          <div className="target-band-track">
            {low != null && high != null ? <span className="target-band-range" style={{ left: at(low), width: `calc(${at(high)} - ${at(low)})` }} /> : null}
            <span className="target-band-tick" style={{ left: at(reading.weight) }} />
            {reading.now != null ? <span className={`target-band-now${reading.out ? " out" : ""}`} style={{ left: at(reading.now), background: reading.out ? undefined : portfolio.color }}
              title={`${portfolio.name}: ${pct(reading.now)}`} /> : null}
          </div>
          <span className="target-band-value figure">
            {reading.now != null ? pct(reading.now) : "n.d."} <span className="muted">su {pct(reading.weight)}{reading.band != null ? ` ± ${band(reading.band)}` : ""}</span>
            {reading.out ? <> <Pill tone="estimate">{reading.out}</Pill></> : null}
          </span>
        </div>;
      })}
      <div className="target-band-scale" aria-hidden="true">
        <span />
        <span className="target-band-steps">{steps.map((step) => <span key={step}>{step === scale ? `${step} %` : step}</span>)}</span>
        <span />
      </div>
    </div>
    <div className="weight-legend target-band-legend">
      <span><i className="legend-tick" />obiettivo</span>
      <span><i className="legend-range" />banda</span>
      <span><i className="legend-dot round" style={{ background: portfolio.color }} />{portfolio.name} oggi</span>
      <span><i className="legend-dot round" style={{ background: "var(--estimate)" }} />fuori banda</span>
      <span>scala 0–{scale} %</span>
    </div>
    <p className="note">{dirty && !creating ? "Tacche e bande seguono le modifiche non salvate. " : ""}Le stesse bande della{" "}
      <Link to={`/portfolios/real/${portfolio.id}?tab=actions`}>Pianificazione</Link>, dove si vede anche quanto comprare o vendere per rientrare.</p>
  </Card>;
}
