import { useHistoryVersion } from "../history/HistoryProvider";
import { useEffect, useMemo, useState } from "react";

import { usePersistentPreference } from "../hooks/usePersistentPreference";
import Caveat from "./Caveat";
import LineChart from "./charts/LineChart";
import SegmentedControl from "./SegmentedControl";
import { SignedFigure } from "./ui/Figure";
import { MeasureStrip, type Measure } from "./ui/Layout";
import type { ChartRow } from "./charts/chartUtils";
import type { ChartMarker } from "./charts/tradeMarkers";
import {
  capitalReturnRows,
  gainRows,
  HISTORY_PERIODS,
  lastValue,
  periodStart,
  returnRows,
  type HistoryPeriod,
  type HistoryView,
} from "../lib/historyViews";
import {
  errorMessage,
  formatCurrency,
  formatDate,
  formatNumber,
  formatPercent,
} from "../lib/format";
import type { PortfolioHistory } from "../types/wealth";

const VALUE_SERIES = "Valore";
const INVESTED_SERIES = "Investito";
const DRAWDOWN_SERIES = "Drawdown";
const VOLATILITY_SERIES = "Volatilita'";
const PORTFOLIO_SERIES = "Portafoglio";
const RETURN_SERIES = "Rendimento TWR";
const CAPITAL_SERIES = "Rendimento sul capitale";
const GAIN_SERIES = "Guadagno";
const CRYPTO_SERIES = "Con le cripto";

const VIEW_KEY = "value-history-view";
const CRYPTO_BAND = [{ from: VALUE_SERIES, to: CRYPTO_SERIES, color: "var(--chart-crypto)" }];

/** La vista scelta, ricordata dal browser: una comodita', non un dato. */
function parseView(value: string | null): HistoryView {
  return value === "capital" || value === "return" || value === "gain"
    ? value
    : "value";
}

/** Un termine di paragone selezionabile: una scheda o un portafoglio a pesi. */
export interface BenchmarkOption {
  /** Chiave opaca ("card:<id>" o "portfolio:<id>"), decodificata da chi fa la fetch. */
  value: string;
  label: string;
  group: string;
}

/**
 * Valore e capitale investito nel tempo. La distanza fra le due linee e' il
 * guadagno prima dei dividendi. Nella vista con i conti mostriamo solo il
 * valore: il capitale delle operazioni non è confrontabile con il patrimonio.
 *
 * Con `benchmarks` compare anche il confronto con un termine di paragone: la
 * curva del benchmark viene sovrapposta all'indice TWR, non al valore, perche'
 * il valore lo muovono anche i versamenti e un portafoglio che cresce solo
 * perche' ci si versa dentro sembrerebbe battere qualsiasi mercato.
 */
export default function ValueHistoryPanel({
  title,
  fetchHistory,
  benchmarks,
  initialBenchmark = "",
  onBenchmarkChange,
  compact = false,
  includeAccounts = false,
}: {
  compact?: boolean;
  includeAccounts?: boolean;
  title: string;
  fetchHistory: (
    start?: string,
    benchmark?: string,
  ) => Promise<PortfolioHistory>;
  benchmarks?: BenchmarkOption[];
  /** Benchmark gia' scelto in passato: il pannello si apre su quello. */
  initialBenchmark?: string;
  /** Chiamata a ogni cambio, per ricordare la scelta oltre la sessione. */
  onBenchmarkChange?: (value: string) => void;
}) {
  const [period, setPeriod] = useState<HistoryPeriod>("max");
  const [chosenView, setChosenView] = usePersistentPreference(VIEW_KEY, parseView);
  const [benchmark, setBenchmark] = useState(initialBenchmark);
  const [loaded, setLoaded] = useState<{
    history: PortfolioHistory;
    fetchHistory: typeof fetchHistory;
    period: HistoryPeriod;
    benchmark: string;
    version: number;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const historyVersion = useHistoryVersion();
  // Mai etichettare i dati della richiesta precedente con una nuova vista.
  const history =
    loaded?.fetchHistory === fetchHistory &&
    loaded.period === period &&
    loaded.benchmark === benchmark &&
    loaded.version === historyVersion
      ? loaded.history
      : null;
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    fetchHistory(periodStart(period), benchmark || undefined)
      .then((result) => {
        if (!cancelled) {
          setLoaded({ history: result, fetchHistory, period, benchmark, version: historyVersion });
        }
      })
      .catch((currentError) => {
        if (!cancelled) setError(errorMessage(currentError));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [period, benchmark, fetchHistory, historyVersion]);

  // Le cripto del Patrimonio: una fascia sopra la curva, dalla prima
  // fotografia. Non entrano nel valore né nel TWR, così il giorno in cui
  // compaiono non sembra un guadagno.
  const cryptoSince = includeAccounts ? history?.crypto_since ?? null : null;
  // Un giorno solo non disegna una fascia, ma il suo punto allargherebbe la
  // scala e schiaccerebbe la curva: la fascia compare dal secondo giorno.
  const cryptoBand = Boolean(cryptoSince)
    && (history?.points ?? []).filter((point) => point.crypto_eur != null).length > 1;
  const rows = useMemo<ChartRow[]>(
    () =>
      (history?.points ?? []).map((point) => ({
        date: point.date,
        [VALUE_SERIES]: point.value_eur,
        ...(!includeAccounts ? { [INVESTED_SERIES]: point.net_invested_eur } : {}),
        ...(cryptoBand ? { [CRYPTO_SERIES]: point.crypto_eur == null ? null : point.value_eur + point.crypto_eur } : {}),
      })),
    [history, includeAccounts, cryptoBand],
  );

  /**
   * I versamenti, appoggiati sulla curva del capitale investito: e' li' che fanno lo
   * scalino, e il pallino grosso spiega lo scalino grosso. Qui non serve rettificare
   * niente per gli split ne' convertire valute -- 'amount_eur' e' gia' in euro.
   */
  const contributionMarkers = useMemo<ChartMarker[]>(() => {
    const investedByDate = new Map(
      (history?.points ?? []).map((point) => [
        point.date,
        point.net_invested_eur,
      ]),
    );
    return (history?.events ?? []).map((event, index) => ({
      key: `${event.date}-${index}`,
      date: event.date,
      kind:
        event.type === "sell" || event.type === "redemption" ? "sell" : "buy",
      value: investedByDate.get(event.date) ?? null,
      amount: event.amount_eur,
      tone: "neutral",
      title: `${eventLabel(event.type)} del ${formatDate(event.date)}`,
      rows: [
        { label: "Importo", value: formatCurrency(event.amount_eur) },
        ...(event.card_name
          ? [{ label: "Strumento", value: event.card_name }]
          : []),
      ],
    }));
  }, [history]);

  const drawdownRows = useMemo<ChartRow[]>(
    () =>
      (history?.points ?? [])
        .filter((point) => point.drawdown_pct != null)
        .map((point) => ({
          date: point.date,
          [DRAWDOWN_SERIES]: point.drawdown_pct ?? null,
        })),
    [history],
  );

  const volatilityRows = useMemo<ChartRow[]>(
    () =>
      (history?.points ?? [])
        .filter((point) => point.rolling_volatility_pct != null)
        .map((point) => ({
          date: point.date,
          [VOLATILITY_SERIES]: point.rolling_volatility_pct ?? null,
        })),
    [history],
  );

  const comparison = history?.benchmark ?? null;

  const comparisonRows = useMemo<ChartRow[]>(() => {
    if (!comparison) return [];
    return (history?.points ?? [])
      .filter(
        (point) => point.benchmark_index != null && point.twr_index != null,
      )
      .map((point) => ({
        date: point.date,
        [PORTFOLIO_SERIES]: point.twr_index ?? null,
        [comparison.name]: point.benchmark_index ?? null,
      }));
  }, [history, comparison]);

  const last = history?.points.at(-1);
  // Con una posizione esclusa dalla curva (niente prezzo o cambio) il valore è
  // parziale: un guadagno calcolato sopra sarebbe inventato — meglio "n.d.".
  const gain =
    last && history?.value_complete !== false
      ? last.value_eur - last.net_invested_eur + last.dividends_eur
      : null;
  const hasTwr = history?.twr_pct != null;
  // Il guadagno in euro vale solo sugli strumenti: con i conti il valore
  // contiene la liquidita', e il capitale delle operazioni non c'entra.
  const canShowGain = !includeAccounts && history?.value_complete !== false;
  const view: HistoryView =
    ((chosenView === "gain" || chosenView === "capital") && !canShowGain) ||
    (chosenView === "return" && !hasTwr)
      ? "value"
      : chosenView;
  const capitalRows = useMemo<ChartRow[]>(
    () => (canShowGain ? capitalReturnRows(history?.points ?? [], CAPITAL_SERIES) : []),
    [history, canShowGain],
  );
  const capitalReturn = lastValue(capitalRows, CAPITAL_SERIES);
  const viewRows = useMemo<ChartRow[]>(() => {
    const points = history?.points ?? [];
    if (view === "capital") return capitalRows;
    if (view === "return") return returnRows(points, RETURN_SERIES);
    if (view === "gain") return gainRows(points, GAIN_SERIES);
    return [];
  }, [history, view, capitalRows]);

  const volatilityWindow = history?.volatility_window_days ?? 90;
  const groups = [...new Set((benchmarks ?? []).map((option) => option.group))];

  const stats: Measure[] = last ? [
    { label: `Valore al ${formatDate(last.date)}`, value: formatCurrency(last.value_eur), detail: cryptoSince ? "senza le cripto" : undefined },
    ...(cryptoSince && last.crypto_eur != null ? [{
      label: "Con le cripto",
      value: formatCurrency(last.value_eur + last.crypto_eur),
      detail: <>di cui cripto <span className="figure">{formatCurrency(last.crypto_eur)}</span></>,
    }] : []),
    ...(!includeAccounts ? [
      { label: "Capitale investito netto", value: formatCurrency(last.net_invested_eur) },
      {
        label: "Guadagno (dividendi inclusi)",
        value: <SignedFigure value={gain} />,
        detail: capitalReturn != null ? `${formatPercent(capitalReturn)} sul capitale medio investito` : undefined,
      },
    ] : []),
    ...(hasTwr ? [{
      label: "Rendimento TWR",
      value: formatPercent(history?.twr_pct),
      detail: <>{history?.twr_annualized_pct != null ? `${formatPercent(history.twr_annualized_pct)} annuo` : "periodo sotto l’anno"}{comparison?.excess_return_pct != null ? <> · <SignedFigure value={comparison.excess_return_pct} kind="percent" /> sul benchmark</> : null}</>,
    }, {
      label: "Max drawdown",
      value: formatPercent(history?.max_drawdown_pct),
      detail: history?.volatility_pct != null ? `volatilità ${formatPercent(history.volatility_pct)} annua` : "massima caduta dal picco",
    }] : []),
  ] : [];
  const warnings = [...new Set(history?.warnings ?? [])];

  return (
    <section className="card history-card">
      <div className="card-head">
        <h2>{title}</h2>
        <div className="card-aside history-controls">
          {rows.length ? <SegmentedControl
            small
            ariaLabel="Grafico"
            options={[
              { value: "value", label: "Valore" },
              ...(canShowGain ? [{ value: "capital", label: "Sul capitale" }] : []),
              { value: "return", label: "Rendimento TWR", disabled: !hasTwr },
              ...(canShowGain ? [{ value: "gain", label: "Guadagno €" }] : []),
            ]}
            value={view}
            onChange={(value) => setChosenView(value as HistoryView)}
          /> : null}
          <SegmentedControl
            small
            ariaLabel="Periodo"
            options={HISTORY_PERIODS.map((option) => ({ value: option.key, label: option.label }))}
            value={period}
            onChange={(value) => setPeriod(value as HistoryPeriod)}
          />
          {benchmarks?.length ? (
            <label className="select-compact">
              <span className="sr-only">Confronta con</span>
              <select
                aria-label="Confronta con"
                value={benchmark}
                onChange={(event) => {
                  setBenchmark(event.target.value);
                  onBenchmarkChange?.(event.target.value);
                }}
              >
                <option value="">Nessun benchmark</option>
                {groups.map((group) => (
                  <optgroup key={group} label={group}>
                    {benchmarks
                      .filter((option) => option.group === group)
                      .map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </select>
            </label>
          ) : null}
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}
      {stats.length ? <MeasureStrip className="history-stats" items={stats} /> : null}

      {rows.length && view === "capital" && viewRows.length ? (
        <>
          <p className="history-note">
            Guadagno dall’inizio del periodo diviso il capitale mediamente
            investito (metodo Modified Dietz): acquisti e vendite non lo muovono,
            e ogni euro pesa per il tempo in cui è stato investito.
          </p>
          <LineChart data={viewRows} symbols={[CAPITAL_SERIES]} suffix="%" yAnchor={0} />
        </>
      ) : rows.length && view === "return" && viewRows.length ? (
        <>
          <p className="history-note">
            Rendimento cumulato degli strumenti dall’inizio del periodo, misurato
            con il TWR: acquisti e vendite non lo muovono. È la misura da
            confrontare con un benchmark.
          </p>
          <LineChart data={viewRows} symbols={[RETURN_SERIES]} suffix="%" yAnchor={0} />
        </>
      ) : rows.length && view === "gain" && viewRows.length ? (
        <>
          <p className="history-note">
            Guadagno in euro dall’inizio del periodo, dividendi inclusi: valore
            meno capitale investito. Un acquisto sposta valore e investito della
            stessa cifra e qui non si vede.
          </p>
          <LineChart data={viewRows} symbols={[GAIN_SERIES]} suffix=" €" yAnchor={0} />
        </>
      ) : rows.length ? (
        <>
          <LineChart
            data={rows}
            symbols={includeAccounts ? (cryptoBand ? [VALUE_SERIES, CRYPTO_SERIES] : [VALUE_SERIES]) : [VALUE_SERIES, INVESTED_SERIES]}
            labels={cryptoSince ? { [VALUE_SERIES]: "Senza le cripto" } : undefined}
            colors={cryptoBand ? { [CRYPTO_SERIES]: "var(--chart-crypto)" } : undefined}
            bands={cryptoBand ? CRYPTO_BAND : undefined}
            suffix=" €"
            markers={includeAccounts ? [] : contributionMarkers}
          />
          {cryptoSince ? (
            <p className="history-note crypto-band-note">
              {cryptoBand ? <>
                Le cripto sono la <strong>fascia arancio</strong> sopra la curva, dal{" "}
                {formatDate(cryptoSince)}, giorno della prima fotografia dei saldi.
                {rows[0]?.date && String(rows[0].date) < cryptoSince
                  ? " Il salto di quel giorno non è un guadagno: prima le cripto c’erano, ma l’app non le conosceva."
                  : null}
              </> : <>
                La curva è senza le cripto: la loro prima fotografia dei saldi è del {formatDate(cryptoSince)}, e la
                fascia arancio sopra la curva compare dal secondo giorno.
              </>}{" "}
              Non entrano nel rendimento TWR.
            </p>
          ) : null}
        </>
      ) : loading || (!history && !error) ? (
        // L'ingombro del grafico che arriverà: la pagina non salta al suo arrivo.
        <div
          className="skeleton skeleton-chart"
          role="status"
          aria-label="Caricamento andamento"
        />
      ) : (
        <div className="empty-chart">
          Nessun andamento disponibile: servono operazioni, prezzi e cambi in
          cache.
        </div>
      )}

      {hasTwr ? (
        <p className="history-note twr-note">
          {includeAccounts ? (
            <>
              Il <strong>TWR</strong> misura la sola componente investita: quanto
              hanno reso gli strumenti, come se fossero un portafoglio unico. Un
              bonifico muove la curva del valore, non questo numero.
            </>
          ) : (
            <>
              Il <strong>TWR</strong> dice quanto hanno reso gli strumenti, ogni
              giorno con lo stesso peso. Il <strong>rendimento sul capitale</strong>{" "}
              pesa i soldi per il tempo in cui sono stati investiti, come il{" "}
              <strong>TIR</strong>. Con versamenti grandi e recenti i due possono
              essere molto diversi, ed entrambi giusti.
            </>
          )}
        </p>
      ) : null}

      {comparison && comparisonRows.length ? (
        <details className="fold history-fold" open>
          <summary><h3>Confronto con {comparison.name}</h3><span className="fold-aside">dal {formatDate(comparison.start_date)}</span></summary>
          <div className="fold-body">
            {comparison.warnings.map((warning) => (
              <Caveat kind="limit" key={warning}>{warning}</Caveat>
            ))}
            <MeasureStrip items={[
              {
                label: "Extra-rendimento",
                value: <SignedFigure value={comparison.excess_return_pct} kind="percent" />,
                detail: comparison.excess_return_pct != null && comparison.excess_return_pct >= 0
                  ? "hai fatto meglio del benchmark" : "hai fatto peggio del benchmark",
              },
              { label: "Il tuo rendimento", value: formatPercent(comparison.portfolio_return_pct), detail: "TWR sul periodo del confronto" },
              { label: "Rendimento benchmark", value: formatPercent(comparison.return_pct), detail: "dividendi reinvestiti" },
              { label: "Volatilità benchmark", value: formatPercent(comparison.volatility_pct), detail: `la tua è ${formatPercent(history?.volatility_pct)}` },
            ]} />
            <MeasureStrip items={[
              { label: "Beta", value: formatNumber(comparison.beta), detail: "1 = ti muovi come lui, 2 = il doppio" },
              { label: "Tracking error", value: formatPercent(comparison.tracking_error_pct), detail: "quanto ti discosti da lui" },
              { label: "Alfa", value: formatPercent(comparison.alpha_pct), detail: "l'extra che il beta non spiega, annuo" },
              { label: "Information ratio", value: formatNumber(comparison.information_ratio), detail: "quanto è costante il distacco" },
            ]} />
            <p className="history-note">
              Le due curve partono dallo stesso punto il {formatDate(comparison.start_date)}: da lì in poi
              la distanza fra loro <strong>è</strong> l'extra-rendimento. Il confronto è fra l'indice TWR e
              il benchmark, non fra i valori: un versamento fa crescere il valore ma non è bravura.
              L'<strong>alfa</strong> è ciò che resta dopo aver tolto quello che spiega il beta (il
              benchmark a leva ha extra-rendimento ma alfa zero); l'<strong>information ratio</strong>{" "}
              misura la costanza del distacco.
            </p>
            <LineChart data={comparisonRows} symbols={[PORTFOLIO_SERIES, comparison.name]} yAnchor={100} />
          </div>
        </details>
      ) : null}

      <details className="fold history-fold risk-details" open={compact ? undefined : true}>
        <summary>
          <h3>Rischio: drawdown e volatilità</h3>
          <span className="fold-aside">max drawdown {formatPercent(history?.max_drawdown_pct)} · volatilità {formatPercent(history?.volatility_pct)}</span>
        </summary>
        <div className="fold-body">
          {drawdownRows.length ? (
            <>
              <h4 className="fold-subhead">Drawdown dell'indice TWR, dal massimo precedente</h4>
              <LineChart data={drawdownRows} symbols={[DRAWDOWN_SERIES]} suffix="%" forceMax={0} />
            </>
          ) : null}
          {volatilityRows.length ? (
            <>
              <h4 className="fold-subhead">Volatilità su {volatilityWindow} giorni</h4>
              <p className="history-note">
                Volatilità annualizzata su una finestra mobile, calcolata sull'indice TWR: un
                versamento sposta il valore, ma non è un rendimento e qui non compare.
              </p>
              <LineChart data={volatilityRows} symbols={[VOLATILITY_SERIES]} suffix="%" forceMin={0} />
            </>
          ) : null}
        </div>
      </details>

      {warnings.length ? (
        <details className="fold history-fold data-warnings">
          <summary><h3>Qualità dei dati dell’andamento · {warnings.length} {warnings.length === 1 ? "avviso" : "avvisi"}</h3></summary>
          <div className="fold-body">
            {warnings.map((warning) => <Caveat kind="limit" key={warning}>{warning}</Caveat>)}
          </div>
        </details>
      ) : null}
    </section>
  );
}

function eventLabel(type: string): string {
  if (type === "tax_payment") return "Addebito fiscale";
  if (type === "sell") return "Vendita";
  if (type === "redemption") return "Rimborso";
  return "Acquisto";
}
