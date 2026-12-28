import { numberOrNull } from "./format";
import type { InstrumentCardSummary } from "../types/instrument";
import type { ProviderLiteral } from "../types/market";

export function expenseRatioToPercent(
  value: number | null | undefined,
): string {
  return value == null ? "" : String(Number((value * 100).toPrecision(12)));
}
export function percentToExpenseRatio(value: string): number | null {
  const percent = numberOrNull(value);
  return percent == null ? null : percent / 100;
}

export function analysisSourceForCard(card: InstrumentCardSummary): {
  provider: ProviderLiteral;
  symbol: string;
} {
  if (card.instrument_type === "stock" || card.instrument_type === "index") {
    return {
      provider: "yahoo",
      symbol:
        card.yahoo_symbol || card.canonical_symbol || card.primary_identifier,
    };
  }
  if (
    card.instrument_type === "bond" ||
    card.instrument_type === "certificate"
  ) {
    return {
      provider: "borsaitaliana",
      symbol: card.isin || card.primary_identifier,
    };
  }
  return {
    provider: "morningstar",
    symbol: card.isin || card.primary_identifier,
  };
}
