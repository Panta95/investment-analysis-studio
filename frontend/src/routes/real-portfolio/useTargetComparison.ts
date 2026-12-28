import { useEffect, useState } from "react";

import { getTargetComparison } from "../../api/targetModels";
import { useHistoryVersion } from "../../history/HistoryProvider";
import { errorMessage } from "../../lib/format";
import type { TargetComparison } from "../../types/targetModels";

/**
 * Il confronto fra pesi e obiettivo del portafoglio: lo leggono la tabella delle
 * posizioni (tacca, banda, ambra) e la Pianificazione. Si rilegge quando cambiano
 * il modello, i numeri del portafoglio o la sua organizzazione.
 */
export function useTargetComparison(portfolioId: string | undefined, deps: unknown[]) {
  const [data, setData] = useState<TargetComparison | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [reload, setReload] = useState(0);
  const historyVersion = useHistoryVersion();
  useEffect(() => {
    if (!portfolioId) return;
    const refresh = (event: Event) => { if ((event as CustomEvent).detail === portfolioId) setReload((n) => n + 1); };
    window.addEventListener("portfolio-organization-saved", refresh);
    return () => window.removeEventListener("portfolio-organization-saved", refresh);
  }, [portfolioId]);
  useEffect(() => {
    if (!portfolioId) return;
    const controller = new AbortController();
    setLoading(true); setError("");
    getTargetComparison(portfolioId, controller.signal)
      .then((comparison) => { if (!controller.signal.aborted) setData(comparison); })
      .catch((reason) => { if (!controller.signal.aborted) { setError(errorMessage(reason)); setData(null); } })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [portfolioId, historyVersion, reload, ...deps]);
  return { data, error, loading, reload: () => setReload((n) => n + 1) };
}
