import { describe, expect, it } from "vitest";
import { emptyRequest, fingerprint, isComplete, mainWarning, minimumFor, tone, viewFrom, withModel } from "../routes/factor-analysis/model";
import type { FactorAnalysisResult } from "../types/factorAnalysis";

describe("analisi fattoriale: modello della pagina", () => {
  it("riconosce le schede e i collegamenti di prima", () => {
    expect(viewFrom("attribution", "")).toBe("contributions");
    expect(viewFrom(null, "#factor-scenarios")).toBe("scenarios");
    expect(viewFrom("reliability", "")).toBe("reliability");
    expect(viewFrom("ignota", "")).toBe("results");
  });
  it("confronta le configurazioni senza fonti vuote e con i nulli uniformi", () => {
    const base = { ...emptyRequest("p"), factors: [{ source: "card" as const, id: "a", role: "equity" as const }] };
    const noisy = { ...base, start: "", factors: [...base.factors, { source: "card" as const, id: "", role: "other" as const }], risk_free_series_id: undefined };
    expect(fingerprint(noisy)).toBe(fingerprint(base));
    expect(fingerprint({ ...base, rolling_window: 48 })).not.toBe(fingerprint(base));
  });
  it("passa a French in dollari e torna in euro con un modello multi-asset", () => {
    const french = withModel(emptyRequest("p"), "french");
    expect([french.currency, french.frequency, french.factors.length, french.rolling_window]).toEqual(["USD", "monthly", 0, 84]);
    expect(isComplete(french)).toBe(true);
    const multi = withModel(french, "multi_asset");
    expect(multi.currency).toBe("EUR");
    expect(multi.factors).toHaveLength(2);
    expect(isComplete(multi)).toBe(false);
  });
  it("calcola il minimo come il backend", () => {
    expect(minimumFor("monthly", 3)).toBe(40);
    expect(minimumFor("monthly", 2)).toBe(36);
    expect(minimumFor("weekly", 6)).toBe(70);
  });
  it("mette in cima le obbligazioni escluse, prima dei problemi del modello", () => {
    const result = {
      target: { weights: [{ card_id: "a", name: "SWDA", weight_pct: 100, price_date: null }], excluded: [{ card_id: "b", name: "BTP 2033", weight_pct: 10, price_date: null }] },
      fit: { warnings: ["Fattori molto correlati"] }, diagnostics: { vif: {} }, rolling: [{}], configuration: { rolling_window: 60 },
    } as unknown as FactorAnalysisResult;
    expect(mainWarning(result)).toMatch(/^BTP 2033 resta fuori dalla simulazione.*L'altro strumento sale da 90% a 100%/);
    expect(mainWarning({ ...result, target: { ...result.target, excluded: [] } })).toBe("Fattori molto correlati");
  });
  it("lascia neutre le cifre quasi nulle", () => {
    expect(tone(-0.01)).toBe("");
    expect(tone(-0.2)).toBe("loss");
    expect(tone(0.3)).toBe("gain");
  });
});
