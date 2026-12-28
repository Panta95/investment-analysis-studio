import { formatCurrency } from "../../lib/format";
import { buildNiceScale } from "./chartUtils";
import type { MonthlyFlow } from "../../types/wealth";

/** Entrate e uscite, mese per mese.
 *
 * Serve un componente nuovo e non si poteva riusare HistogramChart: quello e' un
 * istogramma di *distribuzione* (prende dei valori e li mette nei bin), mentre qui le
 * barre sono categorie -- i mesi -- e ognuna porta due serie. Si somigliano solo a
 * guardarli da lontano.
 *
 * Le uscite scendono sotto lo zero invece di stare accanto alle entrate: e' la forma che
 * rende immediato il numero per cui questo grafico esiste, cioe' se il mese ha chiuso in
 * attivo. Con due barre affiancate bisogna confrontarle a occhio; cosi' basta guardare
 * da che parte pende.
 */
export default function MonthlyFlowChart({
  months,
  emptyHint
}: {
  months: MonthlyFlow[];
  /** Cosa dire (e far fare) quando non c'e' niente da disegnare. */
  emptyHint?: string;
}) {
  // Mesi tutti a zero = niente da disegnare: il backend restituisce comunque i
  // mesi del periodo, e senza questo controllo si disegnavano assi da -2 EUR a
  // +2 EUR attorno a un piano vuoto.
  const hasFlows = months.some((month) => month.income > 0 || month.expense > 0);
  if (!months.length || !hasFlows) {
    return (
      <div className="empty-chart">
        Nessun movimento nel periodo.{emptyHint ? ` ${emptyHint}` : ""}
      </div>
    );
  }

  const width = 960;
  const height = 300;
  const margin = { top: 18, right: 24, bottom: 40, left: 74 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;

  const scale = buildNiceScale({
    values: [
      ...months.map((month) => month.income),
      ...months.map((month) => -month.expense),
      0
    ],
    targetTickCount: 6,
    // Lo zero e' una linea vera e non un punto qualsiasi dell'asse: e' rispetto a quella
    // che si legge se un mese ha chiuso in attivo.
    anchor: 0
  });

  const y = (value: number) =>
    margin.top + plotHeight - ((value - scale.min) / (scale.max - scale.min)) * plotHeight;
  const zeroY = y(0);
  const slot = plotWidth / months.length;
  const barWidth = Math.min(26, slot * 0.3);

  return (
    <div className="svg-chart">
      <div className="chart-legend">
        <span className="legend-item">
          <span className="legend-dot" style={{ background: "var(--measured)" }} />
          Entrate
        </span>
        <span className="legend-item">
          <span className="legend-dot" style={{ background: "var(--loss)" }} />
          Uscite
        </span>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Entrate e uscite per mese">
        <rect
          x={margin.left}
          y={margin.top}
          width={plotWidth}
          height={plotHeight}
          className="chart-plot"
        />
        {scale.ticks.map((tick) => (
          <g key={tick}>
            <line
              x1={margin.left}
              x2={margin.left + plotWidth}
              y1={y(tick)}
              y2={y(tick)}
              className={tick === 0 ? "chart-axis" : "chart-grid"}
            />
            <text
              x={margin.left - 10}
              y={y(tick)}
              dy="0.32em"
              className="chart-axis-label"
              textAnchor="end"
            >
              {formatCurrency(tick)}
            </text>
          </g>
        ))}

        {months.map((month, index) => {
          const center = margin.left + slot * index + slot / 2;
          return (
            <g key={month.month}>
              <rect
                x={center - barWidth - 2}
                y={y(month.income)}
                width={barWidth}
                height={Math.abs(zeroY - y(month.income))}
                className="flow-bar flow-bar-income"
              >
                <title>{`${month.month} · entrate ${formatCurrency(month.income)}`}</title>
              </rect>
              <rect
                x={center + 2}
                y={zeroY}
                width={barWidth}
                height={Math.abs(y(-month.expense) - zeroY)}
                className="flow-bar flow-bar-expense"
              >
                <title>{`${month.month} · uscite ${formatCurrency(month.expense)}`}</title>
              </rect>
              <text
                x={center}
                y={margin.top + plotHeight + 22}
                className="chart-axis-label"
                textAnchor="middle"
              >
                {formatMonth(month.month)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const MONTH_NAMES = [
  "gen",
  "feb",
  "mar",
  "apr",
  "mag",
  "giu",
  "lug",
  "ago",
  "set",
  "ott",
  "nov",
  "dic"
];

/** "2026-07" -> "lug 26". L'anno serve: senza, dodici mesi di storia sembrano uno. */
function formatMonth(month: string): string {
  const [year, monthNumber] = month.split("-");
  return `${MONTH_NAMES[Number(monthNumber) - 1] ?? month} ${year.slice(2)}`;
}
