import { DeltaChip, SignedFigure } from "../../components/ui/Figure";
import { MeasureStrip } from "../../components/ui/Layout";
import ResultLedger, { splitIncome } from "../../components/ui/ResultLedger";
import StackBar from "../../components/ui/StackBar";
import { formatCurrency, formatPercent } from "../../lib/format";
import type { PortfolioPerformance } from "../../types/wealth";

/** Il valore da mostrare: strumenti più la liquidità del conto, se è sua. */
function portfolioValue(performance: PortfolioPerformance) {
  return performance.total_value ?? performance.totals.market_value ?? null;
}

function realizedParts(performance: PortfolioPerformance) {
  const totals = performance.totals;
  const income = splitIncome(totals);
  return { sales: totals.realized_pnl, ...income, total: Math.round((totals.realized_pnl + income.couponsNet + income.dividends) * 100) / 100 };
}

/**
 * La sintesi grande, solo in Posizioni: il valore del portafoglio con la
 * liquidità accanto al risultato scritto come un estratto conto.
 */
export function PortfolioSummary({ performance }: { performance: PortfolioPerformance }) {
  const totals = performance.totals;
  const realized = realizedParts(performance);
  const cash = performance.cash_value;
  const gaining = performance.positions.filter((position) => (position.unrealized_pnl ?? 0) > 0).length;
  return <div className="wealth-hero portfolio-summary">
    <article className="card wealth-card">
      <div className="wealth-card-figure">
        <span className="label">Valore del portafoglio</span>
        <strong className="figure figure-hero wealth-hero-value">{formatCurrency(portfolioValue(performance))}</strong>
        <span className="small muted">
          {cash != null ? "strumenti e liquidità del conto"
            : performance.cash_shared ? "solo strumenti: il conto è condiviso con altri portafogli"
              : performance.account_id ? "solo strumenti" : "solo strumenti: nessun conto collegato"}
        </span>
      </div>
      {cash != null ? <StackBar label="Strumenti e liquidità" legend="both" parts={[
        { key: "instruments", label: "Strumenti", value: totals.market_value ?? 0, color: "var(--measured)" },
        { key: "cash", label: "Liquidità", value: cash, color: "var(--chart-cash)" }
      ]} /> : null}
      <MeasureStrip boxed={false} className="portfolio-mini-stats" items={[
        { label: "Carico", value: formatCurrency(totals.cost_basis), detail: "costo delle posizioni aperte" },
        { label: "TIR annuo", value: formatPercent(performance.xirr_pct), detail: "ACT/365.25, dalle date dei flussi" }
      ]} />
    </article>
    <ResultLedger title="Risultato del portafoglio" figures={{
      unrealized: totals.unrealized_pnl,
      unrealizedPct: totals.unrealized_pnl_pct,
      costBasis: totals.cost_basis,
      sales: realized.sales,
      coupons: realized.coupons,
      accrued: realized.accrued,
      dividends: realized.dividends,
      total: totals.total_pnl,
      taxesPaid: totals.taxes_paid,
      taxesPending: totals.taxes_pending
    }} extra={performance.positions.length ? <span className="small muted ledger-note">
      {gaining} {gaining === 1 ? "posizione" : "posizioni"} su {performance.positions.length} in guadagno
    </span> : null} />
  </div>;
}

/** La fascia delle altre schede: gli stessi numeri in una riga. */
export function PortfolioBand({ performance }: { performance: PortfolioPerformance }) {
  const totals = performance.totals;
  const realized = realizedParts(performance);
  return <MeasureStrip className="portfolio-strip" items={[
    {
      label: "Valore del portafoglio",
      value: formatCurrency(portfolioValue(performance)),
      detail: performance.cash_value != null ? <>di cui liquidità {formatCurrency(performance.cash_value)}</> : "solo strumenti"
    },
    {
      label: "Non realizzato",
      value: <SignedFigure value={totals.unrealized_pnl} />,
      detail: <><DeltaChip value={totals.unrealized_pnl_pct} /> sul carico</>
    },
    {
      label: "Realizzato netto",
      value: <SignedFigure value={realized.total} />,
      detail: <>vendite {formatCurrency(realized.sales)} · proventi {formatCurrency(realized.couponsNet + realized.dividends)}</>
    },
    {
      label: "TIR annuo",
      value: formatPercent(performance.xirr_pct),
      detail: <>risultato <SignedFigure value={totals.total_pnl} /></>
    }
  ]} />;
}
