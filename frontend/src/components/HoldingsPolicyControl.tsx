import type { HoldingsDownloadPolicy } from "../types/instrument";

export const holdingsPolicyLabels: Record<HoldingsDownloadPolicy, string> = {
  enabled: "Download attivo", paused: "In pausa", not_applicable: "Holdings non previste"
};
