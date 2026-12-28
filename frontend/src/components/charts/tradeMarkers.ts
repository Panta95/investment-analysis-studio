import { formatCurrency, formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { TradeTiming } from "../../types/trade";

/**
 * I pallini che marcano le proprie operazioni sopra una serie storica.
 *
 * La regola non negoziabile e' che a essere proporzionale all'importo sia l'*area*
 * del pallino, non il raggio: l'occhio confronta le superfici, e scalando il raggio
 * un acquisto doppio sembrerebbe quadruplo. Da qui la radice quadrata.
 */

export type MarkerKind = "buy" | "sell" | "dividend" | "split";

/** Un pallino in guadagno, in perdita, o senza un verso da mostrare. */
export type MarkerTone = "gain" | "loss" | "neutral";

export interface ChartMarker {
  key: string;
  date: string;
  kind: MarkerKind;
  /** Dove ancorarlo sull'asse y. null = ancorato al fondo (dividendi, split). */
  value: number | null;
  /** La grandezza economica dell'operazione: decide l'area. */
  amount: number;
  tone?: MarkerTone;
  /** Intestazione e righe del tooltip, gia' formattate da chi costruisce il marker. */
  title: string;
  rows: Array<{ label: string; value: string }>;
}

/** Sotto questa soglia un pallino non si vede piu'; sopra, copre la linea. */
export const MARKER_MIN_RADIUS = 4;
export const MARKER_MAX_RADIUS = 16;

/**
 * Raggio proporzionale alla radice dell'importo, cosi' che l'area sia
 * proporzionale all'importo. Il minimo garantisce che un acquisto piccolo resti
 * visibile invece di sparire in un punto.
 */
export function markerRadius(amount: number, maxAmount: number): number {
  if (!(amount > 0) || !(maxAmount > 0)) return MARKER_MIN_RADIUS;
  const ratio = Math.min(1, Math.sqrt(amount / maxAmount));
  return MARKER_MIN_RADIUS + (MARKER_MAX_RADIUS - MARKER_MIN_RADIUS) * ratio;
}

/** L'importo piu' grande, cioe' il riferimento della scala. */
function maxMarkerAmount(markers: ChartMarker[]): number {
  return markers.reduce((largest, marker) => Math.max(largest, marker.amount), 0);
}

/**
 * A quale punto della serie appartiene una data.
 *
 * L'asse x e' per indice, non per data, quindi ogni operazione va agganciata a un
 * punto esistente. Un'operazione puo' cadere in un giorno senza quotazione (una
 * festa, un fondo che pubblica il NAV a giorni alterni): si prende allora la prima
 * quotazione successiva, che e' il primo momento in cui quel prezzo si vede.
 * Le date ISO si ordinano da sole, quindi la ricerca binaria lavora sulle stringhe.
 */
export function indexForDate(dates: string[], date: string): number | null {
  if (!dates.length) return null;
  if (date <= dates[0]) return 0;
  if (date > dates[dates.length - 1]) return null;

  let low = 0;
  let high = dates.length - 1;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (dates[middle] < date) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }
  return low;
}

/** Scarta i marker che cadono fuori dalla serie e ne fissa la posizione. */
export function placeMarkers(
  markers: ChartMarker[],
  dates: string[]
): Array<{ marker: ChartMarker; index: number; radius: number }> {
  const largest = maxMarkerAmount(markers);
  return markers.flatMap((marker) => {
    const index = indexForDate(dates, marker.date);
    if (index == null) return [];
    return [{ marker, index, radius: markerRadius(marker.amount, largest) }];
  });
}

/** I pallini del grafico "Quotazione e acquisti": operazioni, dividendi e split di una risposta di trade-history. */
export function buildMarkers(timing: TradeTiming): ChartMarker[] {
  const currency = timing.currency;
  const trades: ChartMarker[] = timing.trades.map((trade) => {
    const isEntry = trade.type !== "sell" && trade.type !== "redemption";
    const rows = [
      { label: "Quantita'", value: formatNumber(trade.quantity, 4) },
      { label: "Prezzo", value: formatCurrency(trade.price, currency) },
      { label: "Importo", value: formatCurrency(trade.amount, currency) }
    ];
    if (trade.lot_return_pct != null) {
      rows.push({ label: "Oggi", value: formatPercent(trade.lot_return_pct) });
    }
    if (trade.portfolio_name) {
      rows.push({ label: "Portafoglio", value: trade.portfolio_name });
    }
    return {
      key: trade.id,
      date: trade.date,
      kind: trade.type === "sell" || trade.type === "redemption" ? "sell" : "buy",
      value: trade.price,
      amount: trade.amount,
      tone:
        !isEntry || trade.lot_return_pct == null
          ? "neutral"
          : trade.lot_return_pct >= 0
            ? "gain"
            : "loss",
      title: `${label(trade.type)} del ${formatDate(trade.date)}`,
      rows
    };
  });

  const dividends: ChartMarker[] = timing.dividends.map((dividend, index) => ({
    key: `dividend-${dividend.date}-${index}`,
    date: dividend.date,
    kind: "dividend",
    value: null,
    amount: 0,
    title: `Dividendo del ${formatDate(dividend.date)}`,
    rows: [
      {
        label: "Incassato",
        value:
          dividend.amount == null
            ? formatCurrency(dividend.amount_eur, "EUR")
            : formatCurrency(dividend.amount, currency)
      }
    ]
  }));

  const splits: ChartMarker[] = timing.splits.map((split, index) => ({
    key: `split-${split.date}-${index}`,
    date: split.date,
    kind: "split",
    value: null,
    amount: 0,
    title: `Split ${formatNumber(split.ratio, 0)}:1 del ${formatDate(split.date)}`,
    rows: []
  }));

  return [...splits, ...dividends, ...trades];
}

function label(type: string): string {
  if (type === "sell") return "Vendita";
  if (type === "redemption") return "Rimborso";
  if (type === "transfer_in") return "Trasferimento in ingresso";
  return "Acquisto";
}
