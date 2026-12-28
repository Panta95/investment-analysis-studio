/**
 * Il termine di paragone, come lo maneggia il frontend.
 *
 * La chiave e' opaca per il pannello che la mostra ("card:<id>" o
 * "portfolio:<id>"): la codifica e la decodifica stanno qui, in un posto solo,
 * perche' la usano il portafoglio singolo, il patrimonio, i gruppi e gli
 * intermediari — il confronto e' lo stesso ovunque c'e' un indice TWR.
 */

import type { BenchmarkOption } from "../components/ValueHistoryPanel";
import type { InstrumentCardSummary } from "../types/instrument";
import type { PortfolioSummary } from "../types/portfolio";
import type { BenchmarkKind } from "../types/wealth";

export function decodeBenchmark(
  value?: string
): { kind: BenchmarkKind; id: string } | null {
  const separator = value?.indexOf(":") ?? -1;
  if (!value || separator <= 0) return null;
  return {
    kind: value.slice(0, separator) as BenchmarkKind,
    id: value.slice(separator + 1)
  };
}

/** La scelta salvata (due colonne alternative), nella chiave del pannello. */
export function benchmarkKey(
  cardId?: string | null,
  portfolioId?: string | null
): string {
  if (cardId) return `card:${cardId}`;
  if (portfolioId) return `portfolio:${portfolioId}`;
  return "";
}

export function buildBenchmarkOptions(
  cards: InstrumentCardSummary[],
  portfolios: PortfolioSummary[]
): BenchmarkOption[] {
  return [
    // Gli indici restano fuori dal form delle operazioni (un indice non si
    // compra) ma sono il termine di paragone per eccellenza: qui ci vanno.
    ...cards.map((card) => ({
      value: `card:${card.id}`,
      label: card.name || card.canonical_symbol || card.isin || card.id,
      group: "Strumenti e indici"
    })),
    // Un portafoglio reale non puo' fare da benchmark: e' fatto di
    // operazioni, non di pesi, e non ha una curva a se'.
    ...portfolios
      .filter((item) => item.kind !== "real" && item.position_count > 0)
      .map((item) => ({
        value: `portfolio:${item.id}`,
        label: item.name,
        group: "Modelli e benchmark"
      }))
  ];
}
