import { useLayoutEffect, useRef, useState, type MouseEvent } from "react";

import { formatCurrency, formatDate, formatNumber, formatSignedCurrency } from "../../lib/format";
import type { TaxLedgerData } from "../../types/tax";
import { registerRows } from "./model";

type Kind = "reading" | "loss" | "gain" | "expiry";
interface Point { date: string; balance: number; delta: number; kind: Kind; text: string }

const H = 250, L = 64, R = 14, T = 12, B = 26;
const COLORS: Record<Kind, string> = { reading: "var(--muted)", loss: "var(--loss)", gain: "var(--gain)", expiry: "var(--estimate)" };
const LEGEND: [Kind, string][] = [["loss", "Nuove minus (perdite, commissioni)"], ["gain", "Minus usate da una plus"], ["expiry", "Scadenza"]];

/**
 * Il saldo delle minus a gradini: cambia solo nei giorni degli eventi che lo
 * toccano. Un punto per evento, colorato per tipo; la linea tratteggiata è la
 * lettura della banca. Al passaggio del mouse la riga sopra legge l'evento più
 * vicino.
 */
export default function LossPathChart({ ledger }: { ledger: TaxLedgerData }) {
  const state = ledger.state;
  const start = state.snapshot_date ?? state.events[0]?.fiscal_date ?? state.as_of;
  const points: Point[] = [{ date: start, balance: state.initial_balance, delta: 0, kind: "reading", text: state.snapshot_date ? "Lettura della banca, saldo di riferimento" : "Inizio dello storico" }];
  for (const row of registerRows(ledger)) {
    if (row.kind === "expiry") {
      points.push({ date: row.date, balance: row.bucket.balance_after, delta: -Number(row.bucket.amount), kind: "expiry", text: `Scadono le minus di origine ${row.bucket.year}` });
      continue;
    }
    const event = row.event;
    const delta = event.generated - event.used;
    if (Math.abs(delta) < 0.005) continue;
    const fees = event.loss_components && event.loss_components.result === 0 && event.loss_components.fees > 0;
    points.push({ date: row.date, balance: event.balance_after, delta, kind: delta > 0 ? "loss" : "gain",
      text: `${event.card_name}, ${delta > 0 ? fees ? "minus da commissioni" : "vendita in perdita" : "vendita in guadagno"}` });
  }
  const [hover, setHover] = useState<Point | null>(null);
  // Disegnato alla larghezza vera: le scritte degli assi restano a 11 px.
  const host = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(900);
  useLayoutEffect(() => {
    const node = host.current;
    if (!node) return;
    const measure = () => setW(Math.max(320, Math.round(node.clientWidth)));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const end = state.as_of > points[points.length - 1].date ? state.as_of : points[points.length - 1].date;
  const time = (date: string) => new Date(`${date}T00:00:00`).getTime();
  const t0 = time(start), t1 = Math.max(time(end), t0 + 86_400_000);
  const high = niceCeiling(Math.max(...points.map((point) => point.balance), 1));
  const x = (date: string) => L + ((time(date) - t0) / (t1 - t0)) * (W - L - R);
  const y = (value: number) => T + (1 - value / high) * (H - T - B);
  let line = `M${x(points[0].date).toFixed(1)},${y(points[0].balance).toFixed(1)}`;
  for (const point of points.slice(1)) line += `H${x(point.date).toFixed(1)}V${y(point.balance).toFixed(1)}`;
  line += `H${x(end).toFixed(1)}`;
  const area = `${line}V${y(0).toFixed(1)}H${x(points[0].date).toFixed(1)}Z`;
  const ticks = [0, high / 3, (2 * high) / 3, high];
  const months = monthTicks(start, end);
  const last = points[points.length - 1];
  const shown = hover ?? last;

  function move(event: MouseEvent<SVGRectElement>) {
    const box = event.currentTarget.ownerSVGElement!.getBoundingClientRect();
    const px = ((event.clientX - box.left) * W) / box.width;
    setHover(points.reduce((best, point) => Math.abs(x(point.date) - px) < Math.abs(x(best.date) - px) ? point : best));
  }

  return <div className="tax-path-chart" ref={host}>
    <div className="chart-legend">
      <span><i className="tax-line-key" />Saldo delle minus</span>
      {LEGEND.map(([kind, label]) => <span key={kind}><i className="tax-mark" style={{ color: COLORS[kind] }} />{label}</span>)}
      {state.snapshot_date ? <span><i className="tax-dash" />Lettura della banca</span> : null}
    </div>
    <p className="tax-readout" aria-live="polite">
      {hover ? null : "Ultimo evento: "}<b className="figure">{formatDate(shown.date)}</b> · {shown.text}
      {shown.delta ? <> · <span className="figure">{formatSignedCurrency(shown.delta)}</span></> : null} · saldo <b className="figure">{formatCurrency(shown.balance)}</b>
    </p>
    <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={`Saldo delle minus dal ${formatDate(start)} al ${formatDate(end)}: da ${formatCurrency(points[0].balance)} a ${formatCurrency(last.balance)}. Gli eventi sono nel registro.`}>
      <rect x={L} y={T} width={W - L - R} height={H - T - B} className="tax-plot" />
      {ticks.map((tick) => <g key={tick}>
        <line x1={L} x2={W - R} y1={y(tick)} y2={y(tick)} className="tax-grid-line" />
        <text x={L - 8} y={y(tick) + 4} textAnchor="end">{formatAxis(tick)}</text>
      </g>)}
      {months.map(([date, label]) => <g key={date}>
        <line x1={x(date)} x2={x(date)} y1={y(0)} y2={y(0) + 4} className="tax-axis" />
        <text x={x(date)} y={H - 6} textAnchor="middle">{label}</text>
      </g>)}
      {state.snapshot_date ? <line x1={x(start)} x2={x(start)} y1={T} y2={y(0)} className="tax-reading-line" /> : null}
      <path d={area} className="tax-area" />
      <path d={line} className="tax-line" />
      {hover ? <line x1={x(hover.date)} x2={x(hover.date)} y1={T} y2={y(0)} className="tax-axis" /> : null}
      {points.map((point, index) => <circle key={index} cx={x(point.date)} cy={y(point.balance)} r={index ? 5 : 4} fill={COLORS[point.kind]} className="tax-point" />)}
      <rect x={L} y={T} width={W - L - R} height={H - T - B} fill="transparent" onMouseMove={move} onMouseLeave={() => setHover(null)} />
    </svg>
  </div>;
}

function niceCeiling(value: number) {
  const power = 10 ** Math.floor(Math.log10(value));
  const step = [1, 1.5, 2, 3, 5, 6, 10].find((item) => item * power >= value) ?? 10;
  return step * power;
}

const formatAxis = (value: number) => `${formatNumber(value, 0)} €`;

const MONTHS = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"];

/** Le tacche dei mesi: ogni sei mesi su più anni, ogni tre o ogni mese se il
 *  periodo è breve. */
function monthTicks(start: string, end: string): [string, string][] {
  const span = (Number(end.slice(0, 4)) - Number(start.slice(0, 4))) * 12 + Number(end.slice(5, 7)) - Number(start.slice(5, 7));
  const every = span > 36 ? 12 : span > 12 ? 6 : span > 4 ? 3 : 1;
  const ticks: [string, string][] = [];
  let year = Number(start.slice(0, 4)), month = Number(start.slice(5, 7));
  for (;;) {
    month += 1;
    if (month > 12) { month = 1; year += 1; }
    const date = `${year}-${String(month).padStart(2, "0")}-01`;
    if (date > end) break;
    if ((month - 1) % every === 0) ticks.push([date, `${MONTHS[month - 1]} ${year}`]);
  }
  return ticks;
}
