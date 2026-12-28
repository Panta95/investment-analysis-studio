import type { ExposureItem } from "../ExposureList";
import { plural } from "../../lib/format";
import { CHART_COLORS } from "./chartUtils";

/** Grigio della fetta non coperta: non e' un dato, e' l'assenza di dato. */
/** La fetta non coperta: assenza di dato, non una serie. Anche lei dal CSS, così il
 *  tema la può schiarire o scurire come tutto il resto. */
const UNCOVERED_COLOR = "var(--chart-uncovered)";
export const UNCOVERED_LABEL = "Non coperto";

interface Slice {
  label: string;
  weight: number;
  color: string;
  detail: string;
}

/** Cosa sta contando il numero accanto al peso. Nella classe di attivo sono *fondi*
 *  (ogni fondo dichiara la sua quota di azionario e liquidita'); altrove sono *titoli*.
 *  Chiamarli titoli in entrambi i casi diceva una cosa falsa in uno dei due. */
export interface CountUnit {
  one: string;
  many: string;
}

export const HOLDINGS_UNIT: CountUnit = { one: "titolo", many: "titoli" };
export const FUNDS_UNIT: CountUnit = { one: "fondo", many: "fondi" };
export const INSTRUMENTS_UNIT: CountUnit = { one: "strumento", many: "strumenti" };

/**
 * Le fette sono le voci piu' pesanti, la coda raccolta in 'Altre' e la quota
 * non coperta dal look-through.
 *
 * La quota non coperta si disegna e non si normalizza via: un donut che somma
 * sempre a 100 nasconde proprio l'informazione per cui il look-through esiste.
 */
export function buildSlices(
  items: ExposureItem[],
  coveragePct: number | null | undefined,
  maxSlices: number,
  colorByLabel: Record<string, string> | undefined,
  unit: CountUnit = HOLDINGS_UNIT
): Slice[] {
  const positive = items.filter((item) => item.weight > 0);
  const head = positive.slice(0, maxSlices);
  const tail = positive.slice(maxSlices);

  const slices: Slice[] = head.map((item, index) => ({
    label: item.label,
    weight: item.weight,
    color: colorByLabel?.[item.label] ?? CHART_COLORS[index % CHART_COLORS.length],
    detail: item.count ? plural(item.count, unit.one, unit.many) : ""
  }));

  if (tail.length) {
    slices.push({
      label: `Altre (${tail.length})`,
      weight: tail.reduce((sum, item) => sum + item.weight, 0),
      color: CHART_COLORS[head.length % CHART_COLORS.length],
      detail: ""
    });
  }

  const uncovered = coveragePct == null ? 0 : Math.max(100 - coveragePct, 0);
  if (uncovered > 0.005) {
    slices.push({
      label: UNCOVERED_LABEL,
      weight: uncovered,
      color: UNCOVERED_COLOR,
      detail: "aggiorna le holdings"
    });
  }
  return slices;
}

export function coveredWeight(slices: Slice[]): number {
  return slices
    .filter((slice) => slice.label !== UNCOVERED_LABEL)
    .reduce((sum, slice) => sum + slice.weight, 0);
}
