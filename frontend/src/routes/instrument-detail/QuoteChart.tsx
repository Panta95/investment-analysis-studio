import { useMemo, useState } from "react";

import { getCardTradeHistory } from "../../api/portfolios";
import SegmentedControl from "../../components/SegmentedControl";
import TradeMarkersChart from "../../components/charts/TradeMarkersChart";
import type { ChartRow } from "../../components/charts/chartUtils";
import { buildMarkers } from "../../components/charts/tradeMarkers";
import { SignedFigure } from "../../components/ui/Figure";
import { Card } from "../../components/ui/Layout";
import Switch from "../../components/ui/Switch";
import { useHistoryVersion } from "../../history/HistoryProvider";
import { useAsyncResource } from "../../hooks/useAsyncResource";
import { formatDate, formatNumber } from "../../lib/format";
import { useTradePeriods } from "../../hooks/useTradePeriods";
import { tradeHistoryRange, type HistoryPeriod, type TradePeriod } from "../../lib/historyViews";

const PRICE = "Quotazione";
const AVG = "Prezzo medio di carico";
const PERIODS: readonly HistoryPeriod[] = ["1m", "6m", "1y", "3y", "5y", "max"];

/**
 * Quotazione e acquisti a tutta larghezza: la serie, il prezzo medio di carico a
 * gradini e gli acquisti come cerchi con l'area proporzionale all'importo (le
 * cedole e i dividendi come rombi). "I miei acquisti" spento lascia solo la
 * quotazione. Per un'obbligazione la linea del rimborso.
 */
export default function QuoteChart({ cardId, bond, redemption, maturity }: {
  cardId: string;
  bond: boolean;
  redemption?: number;
  maturity?: string | null;
}) {
  const [period, setPeriod] = useState<TradePeriod>("5y");
  const [mine, setMine] = useState(true);
  const historyVersion = useHistoryVersion();
  const { data: timing, loading, error } = useAsyncResource(
    () => getCardTradeHistory(cardId, undefined, tradeHistoryRange(period)),
    [cardId, period, historyVersion]
  );
  const hasTrades = Boolean(timing?.trades.length);
  const periods = useTradePeriods(period, setPeriod, timing?.first_trade_date, PERIODS);
  const showMine = mine && hasTrades;

  const rows = useMemo<ChartRow[]>(() => {
    if (!timing) return [];
    const averages = new Map(timing.avg_cost.map((point) => [point.date, point.price]));
    return timing.prices.map((point) => ({
      date: point.date,
      [PRICE]: point.price,
      [AVG]: showMine ? averages.get(point.date) ?? null : null
    }));
  }, [timing, showMine]);
  const markers = useMemo(() => (timing && showMine ? buildMarkers(timing) : []), [timing, showMine]);

  const first = timing?.prices[0]?.price;
  const last = timing?.prices[timing.prices.length - 1];
  const change = first && last ? (last.price / first - 1) * 100 : null;
  const avg = timing?.summary.avg_cost;
  const unit = bond ? "" : ` ${timing?.currency === "EUR" ? "€" : timing?.currency ?? ""}`;
  const income = Boolean(timing?.dividends.length);

  return <Card className="quote-chart-card" title={showMine ? "Quotazione e acquisti" : "Quotazione"} aside={<>
    {hasTrades ? <Switch checked={mine} onChange={setMine}>I miei acquisti</Switch> : null}
    <SegmentedControl small ariaLabel="Periodo del grafico" value={period} onChange={(value) => setPeriod(value as TradePeriod)}
      options={periods} />
  </>}>
    {error ? <div className="error-banner">{error}</div> : null}
    <div className="quote-legend">
      <span><i className="legend-line" />{PRICE} <b className="figure">{last ? `${formatNumber(last.price, 2)}${unit}` : "—"}</b></span>
      {showMine ? <>
        <span><i className="legend-line legend-line-dashed" />{AVG} <b className="figure">{avg != null ? `${formatNumber(avg, 2)}${unit}` : "—"}</b></span>
        <span><i className="legend-dot legend-dot-buy" />Acquisti</span>
        {income ? <span><i className="legend-diamond" />{bond ? "Cedole" : "Dividendi"}</span> : null}
      </> : null}
      <span>Nel periodo <SignedFigure value={change} kind="percent" /></span>
      {last ? <span className="quote-legend-date figure">{formatDate(last.date)}</span> : null}
    </div>
    {loading && !timing ? <div className="empty-chart">Carico le quotazioni…</div> : (
      <TradeMarkersChart data={rows} priceSeries={PRICE} avgCostSeries={AVG} markers={markers} legend={null}
        reference={bond && redemption ? { value: redemption, label: `rimborso a ${formatNumber(redemption, 0)}${maturity ? ` il ${formatDate(maturity)}` : ""}` } : undefined} />
    )}
    <p className="chart-note">
      {showMine
        ? <>L'area dei cerchi è l'importo investito. Il prezzo medio di carico del grafico non comprende le commissioni, quello della posizione sì. Passa il mouse sui cerchi per i dettagli{income ? `; i rombi sono ${bond ? "le cedole incassate" : "i dividendi incassati"}` : ""}.</>
        : hasTrades ? "Acquisti nascosti: solo la quotazione." : "Non hai operazioni su questo strumento: il grafico mostra solo la quotazione."}
    </p>
  </Card>;
}
