import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { getCardTradeHistory } from "../../api/portfolios";
import SegmentedControl from "../../components/SegmentedControl";
import { buildMarkers } from "../../components/charts/tradeMarkers";
import TradeMarkersChart from "../../components/charts/TradeMarkersChart";
import type { ChartRow } from "../../components/charts/chartUtils";
import { DeltaChip, SignedFigure } from "../../components/ui/Figure";
import { MeasureStrip } from "../../components/ui/Layout";
import { useHistoryVersion } from "../../history/HistoryProvider";
import { useAsyncResource } from "../../hooks/useAsyncResource";
import type { GroupedPosition } from "../../lib/equivalents";
import { formatCurrency, formatDate, formatNumber, formatPrice, formatSignedCurrency } from "../../lib/format";
import { useTradePeriods } from "../../hooks/useTradePeriods";
import { tradeHistoryRange, type TradePeriod } from "../../lib/historyViews";
import { instrumentTypeLabel, transactionTypeLabel } from "../../lib/labels";
import { checkedLabel, positionPriceLabel, providerName } from "../../lib/priceTime";
import type { Transaction } from "../../types/wealth";

const PRICE_SERIES = "Quotazione";
const AVG_COST_SERIES = "Prezzo medio di carico";
const OPERATIONS_SHOWN = 8;

/**
 * Il dettaglio di uno strumento, aperto sotto la sua riga: quotazione, prezzo
 * medio di carico, latente e confronto con un PAC regolare; il grafico della
 * quotazione con il carico a gradini e le operazioni; l'elenco delle operazioni.
 * Un gruppo di strumenti equivalenti mostra invece i suoi membri.
 */
export default function PositionDetail({ position, portfolioId, category, transactions, onRegister, onShowOperations }: {
  position: GroupedPosition;
  portfolioId: string;
  category: string;
  transactions: Transaction[];
  onRegister: (cardId: string) => void;
  onShowOperations: (cardId: string) => void;
}) {
  if (position.members) return <div className="position-detail">
    <div className="position-detail-head">
      <div><h3>{position.card_name}</h3><span className="small muted">Strumenti equivalenti · {category}</span></div>
      <Link className="button button-quiet button-small" to="/models/equivalents">Gestisci strumenti equivalenti</Link>
    </div>
    <table className="data-table data-table-compact">
      <thead><tr><th>Strumento</th><th className="num">Quantità</th><th className="num">Controvalore</th><th className="num">Non realizzato</th></tr></thead>
      <tbody>{position.members.map((member) => <tr key={member.card_id}>
        <td><Link className="row-name" to={`/instruments/${member.card_id}`}>{member.card_name ?? member.card_id}</Link></td>
        <td className="num">{formatNumber(member.quantity, 4)}</td>
        <td className="num">{formatCurrency(member.market_value)}</td>
        <td className="num"><SignedFigure value={member.unrealized_pnl} /> <DeltaChip value={member.unrealized_pnl_pct} /></td>
      </tr>)}</tbody>
    </table>
  </div>;
  return <InstrumentDetail position={position} portfolioId={portfolioId} category={category} transactions={transactions}
    onRegister={onRegister} onShowOperations={onShowOperations} />;
}

/** Data, tipo e fonte del prezzo, l'ultimo controllo e l'eventuale fonte principale ferma. */
function PriceProvenance({ position }: { position: GroupedPosition }) {
  const checked = checkedLabel(position.price_checked_at);
  const replaced = position.price_replaces;
  return <>
    <span className="price-provenance">al {positionPriceLabel(position)}</span>
    {checked ? <span className="price-provenance muted">{position.price_kind === "quote" ? "letto" : "controllato"} {checked}</span> : null}
    {replaced ? <span className="price-provenance warn-text">{providerName(replaced.provider)} è fermo al {formatDate(replaced.trade_date)}</span> : null}
  </>;
}

function InstrumentDetail({ position, portfolioId, category, transactions, onRegister, onShowOperations }: {
  position: GroupedPosition;
  portfolioId: string;
  category: string;
  transactions: Transaction[];
  onRegister: (cardId: string) => void;
  onShowOperations: (cardId: string) => void;
}) {
  // In un portafoglio si guarda prima il tratto dei propri movimenti.
  const [period, setPeriod] = useState<TradePeriod>("trades");
  const historyVersion = useHistoryVersion();
  const { data: timing, loading, error } = useAsyncResource(
    () => getCardTradeHistory(position.card_id, portfolioId, tradeHistoryRange(period), false),
    [position.card_id, portfolioId, period, historyVersion]
  );
  const periods = useTradePeriods(period, setPeriod, timing?.first_trade_date);
  const rows = useMemo<ChartRow[]>(() => {
    if (!timing) return [];
    const averages = new Map(timing.avg_cost.map((point) => [point.date, point.price]));
    return timing.prices.map((point) => ({ date: point.date, [PRICE_SERIES]: point.price, [AVG_COST_SERIES]: averages.get(point.date) ?? null }));
  }, [timing]);
  const markers = useMemo(() => timing ? buildMarkers(timing) : [], [timing]);
  const summary = timing?.summary;
  const operations = transactions.filter((transaction) => transaction.card_id === position.card_id);
  const bond = position.instrument_type === "bond";
  return <div className="position-detail">
    <div className="position-detail-head">
      <div>
        <h3>{position.card_name ?? position.card_id}</h3>
        <span className="small muted"><span className="type-tag">{instrumentTypeLabel(position.instrument_type)}</span>{[position.isin, position.canonical_symbol, category].filter(Boolean).join(" · ")}</span>
      </div>
      <div className="position-detail-actions">
        <Link className="button button-quiet button-small" to={`/instruments/${position.card_id}`}>Scheda strumento</Link>
        <button type="button" className="button button-small" onClick={() => onRegister(position.card_id)}>Registra operazione</button>
      </div>
    </div>
    {position.warnings.length ? <ul className="position-detail-warnings">{position.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul> : null}
    <MeasureStrip boxed={false} className="position-detail-stats" items={[
      { label: "Quotazione", value: formatPrice(position.last_price), detail: position.price_date ? <PriceProvenance position={position} /> : "nessun prezzo" },
      { label: "Prezzo medio di carico", value: formatPrice(position.avg_price ?? position.avg_cost), detail: `${bond ? "nominale " : ""}${formatNumber(position.quantity, position.quantity % 1 ? 4 : 0)}${bond ? "" : " quote"}` },
      { label: "Plus/minus latente", value: <SignedFigure value={position.unrealized_pnl} />, detail: position.unrealized_pnl != null ? <DeltaChip value={position.unrealized_pnl_pct} /> : "n.d." },
      {
        label: "Contro un PAC regolare",
        value: <SignedFigure kind="percent" value={summary?.timing_edge_pct} />,
        detail: summary?.period_avg_price == null ? "servono almeno due acquisti" : `prezzo medio del periodo ${formatPrice(summary.period_avg_price)}`
      }
    ]} />
    <div className="position-detail-body">
      <section className="card position-detail-chart">
        <div className="card-head">
          <span className="label">Quotazione e acquisti</span>
          <div className="card-aside">
            <SegmentedControl small ariaLabel="Periodo della quotazione" value={period} onChange={(value) => setPeriod(value as TradePeriod)}
              options={periods} />
          </div>
        </div>
        {error ? <div className="error-banner">{error}</div> : null}
        {loading && !timing ? <div className="empty-chart">Carico le quotazioni…</div>
          : <TradeMarkersChart data={rows} priceSeries={PRICE_SERIES} avgCostSeries={AVG_COST_SERIES} markers={markers} />}
        <details className="fold">
          <summary><h3>Come si legge</h3></summary>
          <div className="fold-body small muted">
            La linea tratteggiata è il prezzo medio di carico; l'area di ogni pallino è l'importo dell'operazione.
            Prezzi in {timing?.currency ?? "EUR"}, rettificati per gli split e senza commissioni: per questo il carico del grafico
            non coincide con quello in euro della tabella. "Contro un PAC regolare" confronta il tuo prezzo medio con quello che
            avrebbero pagato gli stessi versamenti fatti a intervalli regolari: è un indicatore, non un giudizio.
            {[...new Set(timing?.warnings ?? [])].map((warning) => <span key={warning}> {warning}</span>)}
          </div>
        </details>
      </section>
      <section className="card position-detail-ops">
        <div className="card-head">
          <span className="label">Operazioni · {operations.length}</span>
          <div className="card-aside"><button type="button" className="link-action" onClick={() => onShowOperations(position.card_id)}>Tutte</button></div>
        </div>
        <div className="ops-mini">
          {operations.slice(0, OPERATIONS_SHOWN).map((operation) => <div key={operation.id}>
            <span className="figure muted">{formatDate(operation.trade_date)}</span>
            <span>{transactionTypeLabel(operation.type, position.instrument_type)}{operation.quantity != null && operation.price != null
              ? <span className="muted"> {formatNumber(operation.quantity, operation.quantity % 1 ? 4 : 0)} × {formatPrice(operation.price)}</span> : null}</span>
            <span className="figure">{operation.type === "split" ? "—" : formatSignedCurrency(operation.amount_eur)}</span>
          </div>)}
          {operations.length > OPERATIONS_SHOWN ? <span className="small muted">e altre {operations.length - OPERATIONS_SHOWN}</span> : null}
          {!operations.length ? <span className="small muted">Nessuna operazione nel registro.</span> : null}
        </div>
      </section>
    </div>
  </div>;
}
