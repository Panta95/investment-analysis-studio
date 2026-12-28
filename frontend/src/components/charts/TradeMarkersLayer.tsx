import { ChartMarker, placeMarkers } from "./tradeMarkers";

/** Il tooltip del browser: l'unico che si ha dove non c'e' un tooltip disegnato. */
function nativeTooltip(marker: ChartMarker): string {
  const details = marker.rows.map((row) => `${row.label}: ${row.value}`);
  return [marker.title, ...details].join("\n");
}

/**
 * Il livello dei pallini, sopra una serie storica gia' disegnata.
 *
 * Sta a se' perche' lo usano due grafici diversi: la quotazione di uno strumento
 * con sopra i propri acquisti, e la curva di un portafoglio con sopra i versamenti.
 * Non sa niente di scale ne' di assi: riceve le funzioni di proiezione da chi lo
 * ospita, e si limita a mettere i cerchi dove gli viene detto.
 *
 * La forma, e non solo il colore, distingue un acquisto da una vendita: un cerchio
 * pieno contro un anello vuoto. Il colore resta libero di dire un'altra cosa (se
 * quel lotto oggi e' in guadagno o in perdita) senza restare l'unico canale.
 */
export default function TradeMarkers({
  markers,
  dates,
  xForIndex,
  yForValue,
  topY,
  baselineY,
  onHover,
  onLeave
}: {
  markers: ChartMarker[];
  dates: string[];
  xForIndex: (index: number) => number;
  yForValue: (value: number) => number;
  /** Il bordo alto dell'area: serve alle linee verticali degli split. */
  topY: number;
  /** Dove ancorare i marker senza un valore proprio: il fondo dell'area. */
  baselineY: number;
  onHover?: (marker: ChartMarker, x: number, y: number) => void;
  onLeave?: () => void;
}) {
  if (!markers.length || !dates.length) return null;

  return (
    <g className="chart-markers">
      {placeMarkers(markers, dates).map(({ marker, index, radius }) => {
        const x = xForIndex(index);

        if (marker.kind === "split") {
          // Uno split non ha un prezzo: e' un evento che attraversa tutto il grafico.
          return (
            <line
              key={marker.key}
              x1={x}
              y1={topY}
              x2={x}
              y2={baselineY}
              className="chart-marker-split"
            >
              <title>{nativeTooltip(marker)}</title>
            </line>
          );
        }

        const y = marker.value == null ? baselineY : yForValue(marker.value);
        const tone = marker.tone ?? "neutral";
        const handlers = onHover
          ? {
              onMouseEnter: () => onHover(marker, x, y),
              onMouseLeave: onLeave
            }
          : {};

        if (marker.kind === "dividend") {
          // Un rombo appoggiato all'asse: e' un incasso, non un prezzo.
          const size = 5;
          return (
            <polygon
              key={marker.key}
              points={`${x},${y - size} ${x + size},${y} ${x},${y + size} ${x - size},${y}`}
              className="chart-marker-dividend"
              {...handlers}
            >
              <title>{nativeTooltip(marker)}</title>
            </polygon>
          );
        }

        return (
          <circle
            key={marker.key}
            cx={x}
            cy={y}
            r={radius}
            className={`chart-marker chart-marker-${marker.kind} chart-marker-${tone}`}
            {...handlers}
          >
            <title>{marker.title}</title>
          </circle>
        );
      })}
    </g>
  );
}
