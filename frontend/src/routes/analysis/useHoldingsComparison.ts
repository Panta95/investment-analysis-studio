import { useState } from "react";

import { compareHoldings } from "../../api/analysis";
import { errorMessage } from "../../lib/format";
import type { HoldingsComparison } from "../../types/market";

/** La sovrapposizione delle composizioni fra le schede del Confronto. Si chiede
 *  quando si apre la scheda Composizione, e una volta sola per le stesse schede. */
export function useHoldingsComparison(cardIds: string[]) {
  const [comparison, setComparison] = useState<HoldingsComparison | null>(null);
  const [comparisonKey, setComparisonKey] = useState("");
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState("");

  async function loadComparison() {
    const key = cardIds.join(",");
    if (cardIds.length < 2 || key === comparisonKey) return;
    setComparisonLoading(true);
    setComparisonError("");
    try {
      setComparison(await compareHoldings(cardIds));
      setComparisonKey(key);
    } catch (current) {
      setComparisonError(errorMessage(current));
    } finally {
      setComparisonLoading(false);
    }
  }

  return { comparison, comparisonLoading, comparisonError, loadComparison };
}
