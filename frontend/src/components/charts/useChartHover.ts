import { useCallback, useRef, useState } from "react";

/**
 * Indice del punto piu' vicino al mouse, per crosshair e tooltip.
 *
 * L'SVG e' disegnato in coordinate viewBox e reso a larghezza variabile: la x
 * dell'evento va riportata nello spazio del viewBox, altrimenti il crosshair
 * scivola rispetto al puntatore appena la finestra si stringe.
 */
function useChartHover({
  pointCount,
  viewBoxWidth,
  xForIndex,
  plotLeft,
  plotRight
}: {
  pointCount: number;
  viewBoxWidth: number;
  xForIndex: (index: number) => number;
  plotLeft: number;
  plotRight: number;
}) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);

  const onMouseMove = useCallback(
    (event: React.MouseEvent<SVGSVGElement>) => {
      const svg = svgRef.current;
      if (!svg || pointCount === 0) return;

      const rect = svg.getBoundingClientRect();
      if (rect.width === 0) return;
      const x = (event.clientX - rect.left) * (viewBoxWidth / rect.width);

      if (x < plotLeft || x > plotRight) {
        setHoveredIndex(null);
        return;
      }
      setHoveredIndex(nearestIndex(x, pointCount, xForIndex));
    },
    [pointCount, viewBoxWidth, xForIndex, plotLeft, plotRight]
  );

  const onMouseLeave = useCallback(() => setHoveredIndex(null), []);

  return {
    svgRef,
    hoveredIndex,
    hoveredX: hoveredIndex == null ? null : xForIndex(hoveredIndex),
    handlers: { onMouseMove, onMouseLeave }
  };
}

type PlotMargin = { top: number; right: number; bottom: number; left: number };

/**
 * Un grafico a punti equidistanti: area del disegno, x di ogni punto e hover.
 * Va chiamato prima di ogni uscita anticipata: contiene hook.
 */
export function useIndexedPlot({ width, height, margin, pointCount }: {
  width: number;
  height: number;
  margin: PlotMargin;
  pointCount: number;
}) {
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  const xForIndex = (index: number) =>
    margin.left + (pointCount <= 1 ? 0 : (index / (pointCount - 1)) * plotWidth);
  const hover = useChartHover({
    pointCount,
    viewBoxWidth: width,
    xForIndex,
    plotLeft: margin.left,
    plotRight: width - margin.right
  });
  return { plotWidth, plotHeight, xForIndex, ...hover };
}

/** Ricerca binaria: una curva pluriennale ha migliaia di punti. */
export function nearestIndex(
  x: number,
  pointCount: number,
  xForIndex: (index: number) => number
) {
  let low = 0;
  let high = pointCount - 1;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (xForIndex(middle) < x) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }
  if (low > 0 && Math.abs(xForIndex(low - 1) - x) <= Math.abs(xForIndex(low) - x)) {
    return low - 1;
  }
  return low;
}

/**
 * Posizione orizzontale del tooltip in percentuale della larghezza del grafico,
 * tenuta lontana dai bordi cosi' che il riquadro non esca dal riquadro.
 */
export function tooltipLeftPercent(x: number, viewBoxWidth: number) {
  const percent = (x / viewBoxWidth) * 100;
  return Math.min(Math.max(percent, 12), 88);
}
