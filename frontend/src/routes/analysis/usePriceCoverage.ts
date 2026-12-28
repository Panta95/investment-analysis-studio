import { useState } from "react";

import { getPriceCoverage } from "../../api/prices";
import type { AnalysisInstrument } from "../../lib/analysisPreset";
import type { PriceCoverage } from "../../types/market";

async function coverageOf(instrument: AnalysisInstrument): Promise<PriceCoverage | undefined> {
  try {
    return await getPriceCoverage(instrument.provider, instrument.symbol, instrument.cardId);
  } catch {
    // La copertura è un'informazione in più: senza si va avanti.
    return undefined;
  }
}

/** La copertura dei prezzi di ogni voce del Confronto, per id della voce. */
export function usePriceCoverage() {
  const [coverageById, setCoverageById] = useState<Record<string, PriceCoverage | undefined>>({});

  async function loadCoverage(instrument: AnalysisInstrument) {
    const coverage = await coverageOf(instrument);
    if (coverage) setCoverageById((current) => ({ ...current, [instrument.id]: coverage }));
  }

  async function loadAllCoverages(items: AnalysisInstrument[]) {
    const entries = await Promise.all(items.map(async (instrument) => [instrument.id, await coverageOf(instrument)] as const));
    setCoverageById((current) => ({ ...current, ...Object.fromEntries(entries) }));
  }

  /** La stessa copertura sotto un altro id: cambiare la leva cambia l'id, non i prezzi. */
  function copyCoverage(fromId: string, toId: string, { move = false } = {}) {
    setCoverageById((current) => {
      const next = { ...current, [toId]: current[fromId] };
      if (move) delete next[fromId];
      return next;
    });
  }

  function dropCoverage(id: string) {
    setCoverageById((current) => {
      const next = { ...current };
      delete next[id];
      return next;
    });
  }

  return { coverageById, loadCoverage, loadAllCoverages, copyCoverage, dropCoverage };
}
