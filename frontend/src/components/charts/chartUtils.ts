/**
 * I colori delle serie, presi dal CSS e non scritti qui.
 *
 * Non è pignoleria: un colore scritto in TypeScript è un colore che il tema non può
 * cambiare, e in un tema scuro i sei toni chiari perdono il contrasto (quattro su sei
 * finivano sotto la soglia minima). Passando da `var(--chart-n)` il tema li sostituisce
 * da solo, e questi componenti continuano a non sapere di che colore sia niente.
 *
 * Funziona perché la *proprietà* CSS `fill`/`stroke` accetta var() — l'attributo di
 * presentazione SVG no. Quindi si passano sempre via `style`, mai come attributo.
 */
export const CHART_COLORS = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
  "var(--chart-7)",
  "var(--chart-8)",
  "var(--chart-9)",
  "var(--chart-10)"
];

export type ChartRow = Record<string, number | string | null>;

/**
 * Il colore di ogni serie, legato alla *chiave* e non alla sua posizione.
 *
 * Serve dove le serie si possono spegnere: finché il colore è `CHART_COLORS[i]`
 * con `i` = posizione nell'array passato al grafico, togliere una serie ne
 * ripinge tutte quelle dopo — si spegne un ETF e il modello cambia tinta, che è
 * poi ciò che rende inutile un filtro di visibilità. Va costruita **una volta**
 * sull'elenco completo delle chiavi, e passata ai grafici già fatta: il
 * sottoinsieme mostrato non deve poterla influenzare.
 */
export function colorMapForKeys(keys: string[]): Record<string, string> {
  const map: Record<string, string> = {};
  keys.forEach((key, index) => {
    if (map[key] == null) {
      map[key] = CHART_COLORS[index % CHART_COLORS.length];
    }
  });
  return map;
}

export function buildPath(
  data: ChartRow[],
  symbol: string,
  xForIndex: (index: number) => number,
  yForValue: (value: number) => number,
  bridgeGaps = false
) {
  let path = "";
  let drawing = false;
  data.forEach((row, index) => {
    const rawValue = row[symbol];
    if (rawValue == null || !Number.isFinite(Number(rawValue))) {
      if (!bridgeGaps) drawing = false;
      return;
    }
    const command = drawing ? "L" : "M";
    path += `${command}${xForIndex(index).toFixed(2)},${yForValue(Number(rawValue)).toFixed(2)} `;
    drawing = true;
  });
  return path.trim();
}

export function pickTicks<T>(data: T[], count: number) {
  if (data.length <= count) {
    return data.map((row, index) => ({ row, index }));
  }
  const result: Array<{ row: T; index: number }> = [];
  const step = (data.length - 1) / (count - 1);
  for (let index = 0; index < count; index += 1) {
    const itemIndex = Math.round(index * step);
    result.push({ row: data[itemIndex], index: itemIndex });
  }
  return result;
}

export function latestValue(data: ChartRow[], symbol: string) {
  for (let index = data.length - 1; index >= 0; index -= 1) {
    const value = data[index][symbol];
    if (value != null && Number.isFinite(Number(value))) {
      return Number(value);
    }
  }
  return null;
}

export function buildNiceScale({
  values,
  targetTickCount,
  anchor,
  forceMax,
  forceMin,
  hardMin,
  hardMax,
  integerTicks = false
}: {
  values: number[];
  targetTickCount: number;
  anchor?: number;
  forceMax?: number;
  forceMin?: number;
  hardMin?: number;
  hardMax?: number;
  /** I conteggi non possono avere tacche frazionarie; prezzi e rendimenti invece sì. */
  integerTicks?: boolean;
}) {
  let min = Math.min(...values);
  let max = Math.max(...values);

  if (forceMax != null) max = Math.max(max, forceMax);
  if (forceMin != null) min = Math.min(min, forceMin);
  if (anchor != null) {
    min = Math.min(min, anchor);
    max = Math.max(max, anchor);
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    return { min: 0, max: 1, ticks: [0, 1] };
  }
  if (min === max) {
    const spread = Math.max(Math.abs(min) * 0.1, 1);
    min -= spread;
    max += spread;
  }

  const steps = niceStepCandidates(
    (max - min) / Math.max(targetTickCount - 1, 1),
    integerTicks
  );
  const scales = steps.map((step) =>
    scaleForStep({
      min,
      max,
      step,
      anchor,
      hardMin,
      hardMax
    })
  );
  const rawSpan = max - min;
  const best = scales.reduce((currentBest, scale) => {
    const currentScore = scaleScore(scale, rawSpan, targetTickCount);
    const bestScore = scaleScore(currentBest, rawSpan, targetTickCount);
    return currentScore < bestScore ? scale : currentBest;
  });

  return best;
}

function niceStepCandidates(rawStep: number, integerTicks: boolean) {
  if (!Number.isFinite(rawStep) || rawStep <= 0) return [1];
  const exponent = Math.floor(Math.log10(rawStep));
  const multipliers = [1, 1.5, 2, 2.5, 5, 10];
  const candidates = new Set<number>();

  for (let currentExponent = exponent - 2; currentExponent <= exponent + 3; currentExponent += 1) {
    const base = 10 ** currentExponent;
    multipliers.forEach((multiplier) => {
      const step = multiplier * base;
      if (integerTicks && (step < 1 || !Number.isInteger(step))) return;
      candidates.add(step);
    });
  }

  return Array.from(candidates).sort((left, right) => left - right);
}

/** Numero di decimali necessario per mostrare fedelmente il passo fra le tacche. */
export function axisDecimalsForTicks(ticks: number[]) {
  const steps = ticks
    .slice(1)
    .map((tick, index) => Math.abs(tick - ticks[index]))
    .filter((step) => Number.isFinite(step) && step > 0);
  if (!steps.length) return 0;

  const step = Math.min(...steps);
  for (let decimals = 0; decimals <= 6; decimals += 1) {
    const scaled = step * 10 ** decimals;
    if (Math.abs(scaled - Math.round(scaled)) < 1e-8) return decimals;
  }
  return 6;
}

function scaleForStep({
  min,
  max,
  step,
  anchor,
  hardMin,
  hardMax
}: {
  min: number;
  max: number;
  step: number;
  anchor?: number;
  hardMin?: number;
  hardMax?: number;
}) {
  const origin = anchor ?? 0;
  let scaleMin = origin + Math.floor((min - origin) / step) * step;
  let scaleMax = origin + Math.ceil((max - origin) / step) * step;

  if (hardMin != null) {
    scaleMin = hardMin;
  } else if (scaleMin >= min) {
    scaleMin -= step;
  }
  if (hardMax != null) {
    scaleMax = hardMax;
  } else if (scaleMax <= max) {
    scaleMax += step;
  }
  if (scaleMax <= scaleMin) {
    scaleMax = scaleMin + step;
  }

  const ticks: number[] = [];
  for (let value = scaleMin; value <= scaleMax + step / 2; value += step) {
    ticks.push(Number(value.toFixed(8)));
  }

  return {
    min: scaleMin,
    max: scaleMax,
    ticks
  };
}

function scaleScore(
  scale: { min: number; max: number; ticks: number[] },
  rawSpan: number,
  targetTickCount: number
) {
  const tickPenalty = Math.abs(scale.ticks.length - targetTickCount) * 10;
  const tooFewPenalty = scale.ticks.length < 4 ? 60 : 0;
  const tooManyPenalty = scale.ticks.length > 12 ? 120 : 0;
  const wastePenalty = rawSpan > 0 ? ((scale.max - scale.min) / rawSpan - 1) * 4 : 0;
  return tickPenalty + tooFewPenalty + tooManyPenalty + wastePenalty;
}

export function chartDateSpanDays(data: ChartRow[]) {
  const first = parseChartDate(data[0]?.date);
  const last = parseChartDate(data[data.length - 1]?.date);
  if (!first || !last) return 0;
  return Math.max(0, Math.round((last.getTime() - first.getTime()) / 86_400_000));
}

export function dateTickCount(spanDays: number, dataLength: number) {
  if (dataLength <= 1) return dataLength;
  if (spanDays <= 120) return Math.min(dataLength, 7);
  if (spanDays <= 365) return Math.min(dataLength, 8);
  if (spanDays <= 365 * 3) return Math.min(dataLength, 9);
  if (spanDays <= 365 * 7) return Math.min(dataLength, 10);
  return Math.min(dataLength, 11);
}

function parseChartDate(value: unknown) {
  if (!value) return null;
  const date = new Date(`${String(value)}T00:00:00`);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatAxisDate(value: string, spanDays: number) {
  if (!value) return "";
  const date = new Date(`${value}T00:00:00`);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (input: number) => String(input).padStart(2, "0");
  if (spanDays <= 120) {
    return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}`;
  }
  return `${pad(date.getMonth() + 1)}/${String(date.getFullYear()).slice(-2)}`;
}
