import type { ExposureItem } from "../components/ExposureList";

/**
 * Colore per classe di attivo: qui e' un significato, non una posizione in una
 * palette. Le etichette arrivano da _ASSET_CLASS_LABELS del backend.
 */
export const ASSET_CLASS_COLORS: Record<string, string> = {
  Azionario: "var(--chart-1)",
  Obbligazionario: "var(--chart-3)",
  "Liquidita'": "var(--chart-2)",
  Liquidità: "var(--chart-2)",
  Certificati: "var(--chart-4)",
  Altro: "var(--chart-5)",
  "Non classificato": "var(--chart-uncovered)"
};

/** Bucket salvati in instrument_asset_allocation, in ordine di lettura.
 *  'certificate' non arriva da uno snapshot Morningstar come gli altri: lo
 *  produce il backend per le posizioni in certificati, che sono la propria
 *  esposizione e non hanno un sottostante da sfogliare. */
const ASSET_CLASS_FIELDS: Array<[string, string]> = [
  ["equity", "Azionario"],
  ["bond", "Obbligazionario"],
  ["cash", "Liquidita'"],
  ["certificate", "Certificati"],
  ["other", "Altro"],
  ["not_classified", "Non classificato"]
];

/** Trasforma la ripartizione grezza della scheda in voci per il donut. */
export function assetAllocationItems(
  allocation: Record<string, unknown> | null | undefined
): ExposureItem[] {
  if (!allocation) return [];
  const items: ExposureItem[] = [];
  for (const [field, label] of ASSET_CLASS_FIELDS) {
    const value = Number(allocation[field]);
    if (Number.isFinite(value) && value > 0) {
      items.push({ label, weight: value, count: 0 });
    }
  }
  return items;
}
