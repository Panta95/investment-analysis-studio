import { useCallback, useMemo, useState } from "react";
import type { EquivalentChoiceLists } from "../api/portfolios";

export type EquivalentSide = "buy" | "sell";

/**
 * Quale strumento di un gruppo di equivalenti comprare, e da quale vendere per
 * primo: una scelta del momento, che vale per la sessione della pagina e la
 * condividono il riallineamento e il piano di ingresso. Senza scelta decide il
 * backend: l'ultimo acquistato, e il meno tassato.
 */
export function useEquivalentChoices() {
  const [choices, setChoices] = useState<Record<EquivalentSide, Record<string, string>>>({ buy: {}, sell: {} });
  const choose = useCallback((side: EquivalentSide, groupId: string, cardId: string | null) => {
    setChoices(current => {
      const next = { ...current[side] };
      if (cardId) next[groupId] = cardId; else delete next[groupId];
      return { ...current, [side]: next };
    });
  }, []);
  const lists: EquivalentChoiceLists = useMemo(
    () => ({ buyWith: Object.values(choices.buy).sort(), sellWith: Object.values(choices.sell).sort() }),
    [choices]
  );
  return { lists, choose };
}
