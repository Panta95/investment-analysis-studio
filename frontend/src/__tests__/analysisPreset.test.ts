import { describe, expect, it } from "vitest";

import {
  createInstrument,
  normalizeLeverage,
  presetFromServer,
  presetFromStored,
  presetPayload
} from "../lib/analysisPreset";
import type { AnalysisPreset } from "../lib/analysisPreset";
import { toAnalysisInputs } from "../routes/analysis/model";

function preset(overrides: Partial<AnalysisPreset> = {}): AnalysisPreset {
  return {
    id: "p1",
    name: "Core + modello",
    instruments: [
      createInstrument({
        provider: "morningstar",
        symbol: "IE00B4L5Y983",
        displayName: "iShares Core MSCI World",
        source: "search",
        cardId: "card-1",
        secondary: "ETF - Milano",
        itemRange: 3
      })
    ],
    portfolioIds: ["model-60-40"],
    componentPortfolioIds: ["model-60-40"],
    startDate: "2019-01-01",
    endDate: "2026-07-23",
    selectedPeriodPreset: "5y",
    maxRangeStrategy: "newest",
    rollingWindowValue: 6,
    rollingWindowUnit: "month",
    rollingWindowPosition: "end",
    currencyMode: "native",
    hiddenKeys: ["AGGH"],
    ...overrides
  };
}

describe("presetPayload / presetFromStored", () => {
  it("conserva tutto ciò che compone l'analisi", () => {
    const original = preset();
    const restored = presetFromStored({
      ...presetPayload(original),
      id: original.id,
      name: original.name
    });

    expect(restored).toEqual(original);
  });

  it("conserva il listing Morningstar scelto", () => {
    // Senza itemRange, dopo un salva/ricarica "Aggiorna prezzi" scaricava il primo
    // listing: altra borsa, altra valuta, altri prezzi.
    const restored = presetFromStored({
      ...presetPayload(preset()),
      name: "Core + modello"
    });

    expect(restored?.instruments[0].itemRange).toBe(3);
  });

  it("accetta una configurazione fatta di soli portafogli", () => {
    const restored = presetFromStored({
      ...presetPayload(preset({ instruments: [] })),
      name: "Solo modelli"
    });

    expect(restored?.instruments).toEqual([]);
    expect(restored?.portfolioIds).toEqual(["model-60-40"]);
  });

  it("scarta una configurazione senza né strumenti né portafogli", () => {
    const restored = presetFromStored({
      ...presetPayload(preset({ instruments: [], portfolioIds: [] })),
      name: "Vuota"
    });

    expect(restored).toBeNull();
  });

  it("scarta l'espansione di un portafoglio non più selezionato", () => {
    // Può succedere deselezionando un portafoglio dopo averlo espanso: un id
    // orfano nella richiesta non vuol dire niente.
    const restored = presetFromStored({
      ...presetPayload(preset()),
      portfolioIds: ["altro"],
      name: "Orfana"
    });

    expect(restored?.componentPortfolioIds).toEqual([]);
  });
});

describe("presetFromServer", () => {
  it("legge i payload della versione 1", () => {
    // Salvati prima che esistessero portafogli, valuta e serie spente: devono
    // continuare a caricarsi, con i default, senza migrazioni sul database.
    const restored = presetFromServer({
      id: "w1",
      name: "Vecchia watchlist",
      payload: {
        instruments: [
          { provider: "yahoo", symbol: "VWCE.DE", displayName: "Vanguard All-World", source: "manual" }
        ],
        startDate: "2020-01-01",
        endDate: "2025-01-01",
        selectedPeriodPreset: "5y",
        maxRangeStrategy: "oldest",
        rollingWindowValue: 12,
        rollingWindowUnit: "month",
        rollingWindowPosition: "start"
      },
      created_at: "2025-01-01T00:00:00Z",
      updated_at: "2025-01-01T00:00:00Z"
    });

    expect(restored?.name).toBe("Vecchia watchlist");
    expect(restored?.instruments).toHaveLength(1);
    expect(restored?.portfolioIds).toEqual([]);
    expect(restored?.componentPortfolioIds).toEqual([]);
    expect(restored?.currencyMode).toBe("eur");
    expect(restored?.hiddenKeys).toEqual([]);
    expect(restored?.maxRangeStrategy).toBe("oldest");
  });

  it("legge anche il formato a soli simboli", () => {
    const restored = presetFromServer({
      id: "w0",
      name: "Preistorica",
      payload: { provider: "yahoo", symbols: ["SWDA.MI", "AGGH.MI"] },
      created_at: "2024-01-01T00:00:00Z",
      updated_at: "2024-01-01T00:00:00Z"
    });

    expect(restored?.instruments.map((item) => item.symbol)).toEqual(["SWDA.MI", "AGGH.MI"]);
  });
});

describe("leva sugli strumenti", () => {
  const world = {
    provider: "morningstar" as const,
    symbol: "IE00B4L5Y983",
    displayName: "iShares Core MSCI World",
    source: "search" as const
  };

  it("distingue lo stesso strumento a leve diverse senza toccare l'id a 1×", () => {
    expect(createInstrument(world).id).toBe("morningstar:IE00B4L5Y983");
    expect(createInstrument({ ...world, leverage: 1 }).id).toBe("morningstar:IE00B4L5Y983");
    expect(createInstrument({ ...world, leverage: 2 }).id).toBe("morningstar:IE00B4L5Y983@2x");
  });

  it("conserva la leva nel salvataggio, e senza campo vale 1×", () => {
    const saved = presetPayload(
      preset({ instruments: [createInstrument(world), createInstrument({ ...world, leverage: 2.5 })] })
    );
    const restored = presetFromStored({ ...saved, id: "p1", name: "Leva" });

    expect(restored?.instruments.map((item) => item.leverage ?? 1)).toEqual([1, 2.5]);
    expect(restored?.instruments[0]).not.toHaveProperty("leverage");
  });

  it("scarta le leve fuori intervallo", () => {
    expect(normalizeLeverage("0")).toBeNull();
    expect(normalizeLeverage(-2)).toBeNull();
    expect(normalizeLeverage(11)).toBeNull();
    expect(normalizeLeverage("1.5")).toBe(1.5);
  });

  it("invia la leva solo quando non è 1", () => {
    expect(
      toAnalysisInputs([createInstrument(world), createInstrument({ ...world, leverage: 3 })])
    ).toEqual([
      { provider: "morningstar", symbol: "IE00B4L5Y983" },
      { provider: "morningstar", symbol: "IE00B4L5Y983", leverage: 3 }
    ]);
  });
});
