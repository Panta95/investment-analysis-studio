import { useEffect, useMemo } from "react";

import { tradePeriods, type HistoryPeriod, type TradePeriod } from "../lib/historyViews";

/**
 * Le opzioni del periodo di un grafico di quotazione e acquisti. "Operazioni"
 * compare solo se sullo strumento ci sono movimenti; se era scelto (o è il
 * predefinito) e non ce ne sono, il grafico ripiega su "Max".
 *
 * `firstTradeDate` è undefined finché la risposta non è arrivata.
 */
export function useTradePeriods(
  period: TradePeriod,
  setPeriod: (period: TradePeriod) => void,
  firstTradeDate: string | null | undefined,
  keys?: readonly HistoryPeriod[],
) {
  const loaded = firstTradeDate !== undefined;
  const hasTrades = loaded ? Boolean(firstTradeDate) : period === "trades";
  useEffect(() => {
    if (loaded && !firstTradeDate && period === "trades") setPeriod("max");
  }, [loaded, firstTradeDate, period, setPeriod]);
  return useMemo(
    () => tradePeriods(hasTrades, keys).map((option) => ({ value: option.key, label: option.label })),
    [hasTrades, keys],
  );
}
