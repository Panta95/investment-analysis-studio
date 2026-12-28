import { describe, expect, it } from "vitest";
import { CHART_COLORS } from "../components/charts/chartUtils";
import { createInstrument } from "../lib/analysisPreset";
import {
  analysisScope,
  freshComponentKeys,
  selectionItems,
  seriesView,
  withInstrument
} from "../routes/analysis/selection";
import type { AnalysisResponse, InstrumentSummary } from "../types/market";
import type { PortfolioSummary } from "../types/portfolio";

const vwce = createInstrument({ provider: "morningstar", symbol: "IE00BK5BQT80", displayName: "Vanguard FTSE All-World", source: "card", cardId: "c1", secondary: "VWCE - Vanguard - ETF", label: "VWCE" });
const spy = createInstrument({ provider: "yahoo", symbol: "spy", displayName: "SPDR S&P 500", source: "manual" });
const spyLeva = createInstrument({ provider: "yahoo", symbol: "spy", displayName: "SPDR S&P 500", source: "manual", leverage: 2 });

function summary(key: string, extra: Partial<InstrumentSummary> = {}): InstrumentSummary {
  return { symbol: key, provider: "yahoo", analysis_key: key, first_date: "2020-01-01", last_date: "2024-01-01", observations: 10, ...extra };
}

function response(instruments: InstrumentSummary[]): AnalysisResponse {
  return { instruments, requested_symbols: instruments.map((item) => item.analysis_key ?? item.symbol) } as AnalysisResponse;
}

describe("selezione del Confronto", () => {
  it("strumenti prima e portafogli poi, con il colore della posizione", () => {
    const model = { id: "m1", name: "60/40", kind: "model", allocation_mode: "weight", rebalancing: "monthly" } as unknown as PortfolioSummary;
    const real = { id: "r1", name: "Conto", kind: "real", allocation_mode: "quantity" } as unknown as PortfolioSummary;
    const items = selectionItems([vwce, spyLeva], ["m1", "r1", "sparito"], [model, real], false);
    expect(items.map((item) => [item.kind, item.title, item.detail])).toEqual([
      ["instrument", "VWCE", "Vanguard FTSE All-World"],
      ["instrument", "SPY", "SPDR S&P 500, a leva 2×"],
      ["model", "60/40", "modello, ribilanciamento mensile"],
      ["real", "Conto", "portafoglio reale, rendimento TWR"],
      ["model", "Non più disponibile", ""],
    ]);
    expect(items[1].dashed).toBe(true);
    expect(items.map((item) => item.color)).toEqual([0, 1, 2, 3, 4].map((index) => CHART_COLORS[index % CHART_COLORS.length]));
    expect(selectionItems([], ["m1"], [], true)[0].title).toBe("Caricamento…");
  });

  it("le posizioni di un portafoglio prendono il suo colore e sono tratteggiate", () => {
    const view = seriesView(response([
      summary("a", { label: "A" }),
      summary("p"),
      summary("p:x", { parent_key: "p" }),
      summary("a@2x", { leverage: 2 }),
    ]));
    expect(view.topKeys).toEqual(["a", "p", "a@2x"]);
    expect(view.seriesColors["p:x"]).toBe(view.seriesColors.p);
    expect([...view.dashedKeys]).toEqual(["p:x", "a@2x"]);
    expect(view.seriesLabels.a).toBe("A");
    expect(seriesView(null).allSeriesKeys).toEqual([]);
  });

  it("solo le posizioni nuove nascono nascoste", () => {
    const before = response([summary("p"), summary("p:x", { parent_key: "p" })]);
    const after = response([summary("p"), summary("p:x", { parent_key: "p" }), summary("p:y", { parent_key: "p" })]);
    expect(freshComponentKeys(before, after)).toEqual(["p:y"]);
    expect(freshComponentKeys(null, before)).toEqual(["p:x"]);
  });

  it("l'aggiornamento chiede le schede e i simboli senza scheda una volta sola", () => {
    expect(analysisScope([vwce, spy, spyLeva], ["m1"])).toEqual({
      portfolio_ids: ["m1"],
      card_ids: ["c1"],
      symbols: [{ provider: "yahoo", symbol: "SPY", item_range: null }],
    });
  });

  it("lo stesso simbolo con una scheda arricchisce la voce invece di ripeterla", () => {
    const manual = createInstrument({ provider: "morningstar", symbol: "IE00BK5BQT80", displayName: "VWCE", source: "manual" });
    const list = [manual];
    expect(withInstrument(list, manual)).toBe(list);
    const enriched = withInstrument(list, vwce);
    expect(enriched).toHaveLength(1);
    expect(enriched[0]).toMatchObject({ cardId: "c1", source: "card", displayName: "Vanguard FTSE All-World" });
    expect(withInstrument(list, spy)).toHaveLength(2);
  });
});
