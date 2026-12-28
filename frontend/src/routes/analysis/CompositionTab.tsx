import { useEffect, useState } from "react";

import { SignedFigure } from "../../components/ui/Figure";
import { Card } from "../../components/ui/Layout";
import { formatPercent, formatSignedPercent } from "../../lib/format";
import type { AnalysisResponse, InstrumentSummary } from "../../types/market";
import EtfOverlap from "./EtfOverlap";
import type { AnalysisWorkspace } from "./useAnalysisWorkspace";

function Bar({ value, scale }: { value: number; scale: number }) {
  const width = scale > 0 ? Math.abs(value) / scale * 50 : 0;
  return <span className="contrib-bar" aria-hidden="true">
    <span className={value >= 0 ? "contrib-gain" : "contrib-loss"}
      style={value >= 0 ? { left: "50%", width: `${width}%` } : { left: `${50 - width}%`, width: `${width}%` }} />
  </span>;
}

/** Da dove viene il risultato di un modello (in punti) o di un portafoglio reale (in euro). */
function Contributions({ summary, totalReturn }: { summary: InstrumentSummary; totalReturn: number | null }) {
  const real = summary.portfolio_kind === "real";
  const rows = [...summary.contributions ?? []].sort((a, b) =>
    (real ? (b.contribution_eur ?? 0) - (a.contribution_eur ?? 0) : (b.contribution_pct ?? 0) - (a.contribution_pct ?? 0)));
  const amount = (row: (typeof rows)[number]) => (real ? row.contribution_eur : row.contribution_pct) ?? 0;
  const total = rows.reduce((sum, row) => sum + amount(row), 0);
  const scale = Math.max(...rows.map((row) => Math.abs(amount(row))), Math.abs(total), 0.01) * 1.05;
  const figure = (value: number) => real ? <SignedFigure value={value} />
    : <span className={`figure ${value > 0 ? "gain" : value < 0 ? "loss" : ""}`}>{formatSignedPercent(value, 1).replace(/\s?%$/, " pp")}</span>;
  if (!rows.length) return <p className="empty-state">Nessuna posizione con un risultato nel periodo.</p>;
  return <div className="contrib-list cmp-contrib">
    {rows.map((row) => <div className="contrib-row" key={row.card_id ?? row.name}>
      <span className="contrib-name">{row.name}
        <span className="sub">{real ? "risultato in euro, al netto di acquisti e vendite"
          : [row.weight_pct != null ? `peso iniziale ${formatPercent(row.weight_pct, 0)}` : null,
            row.return_pct != null ? `lo strumento ha fatto ${formatSignedPercent(row.return_pct, 1)}` : null].filter(Boolean).join(" · ")}</span>
      </span>
      <Bar value={amount(row)} scale={scale} />
      {figure(amount(row))}
    </div>)}
    <div className="contrib-row contrib-total">
      <span className="contrib-name">{summary.display_name}
        <span className="sub">{real ? "risultato del periodo" : `somma dei contributi, uguale al rendimento ${formatSignedPercent(totalReturn, 1)}`}</span></span>
      <span />
      {figure(total)}
    </div>
  </div>;
}

/**
 * Composizione: da dove viene il risultato dei modelli e dei portafogli del
 * confronto (si sceglie quale), e quanto si sovrappongono gli ETF.
 */
export default function CompositionTab({ ws, analysis }: { ws: AnalysisWorkspace; analysis: AnalysisResponse }) {
  const portfolios = analysis.instruments.filter((item) => item.contributions?.length != null && item.portfolio_kind);
  const [chosen, setChosen] = useState("");
  const current = portfolios.find((item) => item.analysis_key === chosen) ?? portfolios[0];
  const metric = analysis.metrics.find((row) => row.symbol === current?.analysis_key);
  const { cardIdsInView, comparison, comparisonLoading, comparisonError, loadComparison } = ws;
  useEffect(() => { void loadComparison(); }, [cardIdsInView.join(",")]);
  // Le etichette degli ETF: il ticker della voce, se c'è nel confronto.
  const cardLabels = Object.fromEntries(ws.instruments.flatMap((instrument) => instrument.cardId
    ? [[instrument.cardId, analysis.instruments.find((item) => item.symbol === instrument.symbol && (item.leverage ?? 1) === 1)?.label ?? instrument.symbol]] : []));

  return <>
    <Card title="Da dove viene il risultato" aside={portfolios.length > 1 ? <select className="select-compact" aria-label="Portafoglio di cui vedere i contributi"
      value={current?.analysis_key ?? ""} onChange={(event) => setChosen(event.target.value)}>
      {portfolios.map((item) => <option key={item.analysis_key} value={item.analysis_key ?? ""}>{item.display_name}</option>)}
    </select> : undefined}>
      {current ? <>
        <p className="small muted card-lead">{current.portfolio_kind === "real"
          ? <>Per un portafoglio reale il contributo è in euro: quanto ha reso ogni posizione nel periodo, al netto del denaro messo dentro o tolto.</>
          : <><b>Rendimento</b> è come è andato lo strumento; <b>contributo</b> è quanto ne è arrivato al modello, ribilanciamenti compresi.</>}</p>
        <Contributions summary={current} totalReturn={typeof metric?.total_return_pct === "number" ? metric.total_return_pct : null} />
      </> : <p className="empty-state">Aggiungi un modello o un portafoglio al confronto per vedere quanto ha portato ciascuna posizione.</p>}
    </Card>
    <Card title="Sovrapposizione degli ETF">
      {cardIdsInView.length < 2 ? <p className="empty-state">Servono almeno due strumenti dall'archivio con la composizione salvata.</p>
        : comparisonError ? <div className="error-banner">{comparisonError}</div>
          // Un confronto con altri ETF riparte dalla zona predefinita.
          : comparison ? <EtfOverlap key={comparison.etfs.map((etf) => etf.card_id).join(",")} comparison={comparison} labels={cardLabels} />
            : <p className="empty-state">{comparisonLoading ? "Confronto delle composizioni…" : ""}</p>}
    </Card>
  </>;
}
