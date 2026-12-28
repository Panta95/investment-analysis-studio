import { describe, expect, it } from "vitest";

import { lastOperation, shortDate, sortCards, todoLines } from "../routes/portfolios/model";
import type { RealPortfolioCard } from "../types/portfolio";

function card(overrides: Partial<RealPortfolioCard>): RealPortfolioCard {
  return {
    id: "p1", name: "Core", color_index: 0, description: null, account_id: "a", account_name: "Directa", cash_shared: false,
    target: { kind: "categories", id: "t", name: "Crescita" }, start_date: "2025-01-15", transaction_count: 3,
    last_transaction: { type: "buy", card_name: "IEGA", trade_date: "2026-10-28" }, position_count: 2,
    market_value: 1000, cost_basis: 800, unrealized_pnl: 200, unrealized_pnl_pct: 25, xirr_pct: 10,
    one_year: { return_pct: 5, since: null, spark: [], error: null }, todo: [], ...overrides,
  };
}

describe("voci da fare delle card dei portafogli", () => {
  it("una categoria fuori banda dice di quanto e verso dove", () => {
    const [line] = todoLines(card({ todo: [{ kind: "out_of_band", label: "Obbligazionario", row_kind: "category", direction: "sotto", actual_pct: 16.9, target_pct: 20, band_pp: 2, delta_value: 750, denominator: "Portafoglio" }] }));
    expect(line.lead).toBe("Obbligazionario sotto la banda");
    expect(line.title).toBe("16,9 % contro 20 % ± 2");
    expect(line.detail?.replace(/\u00a0/g, " ")).toBe("Obiettivo Crescita · circa 750,00 € da comprare");
    expect(line.action).toEqual({ label: "Pianificazione", to: "/portfolios/real/p1?tab=actions" });
  });

  it("una bozza d'importazione si riprende dalla sua bozza", () => {
    const [line] = todoLines(card({ todo: [{ kind: "import_draft", batch_id: "b 1", created_at: "2026-10-28T18:00:00Z", rows_to_work: 7, row_count: 20, document_count: 6 }] }));
    expect(line.title).toBe("7 righe da lavorare");
    expect(line.detail).toBe("Caricata il 28/10 · 6 documenti");
    expect(line.action).toEqual({ label: "Riprendi", to: "/portfolios/real/p1/imports?batch=b%201" });
  });

  it("i prezzi fermi si aggiornano dalla card", () => {
    const [line] = todoLines(card({ todo: [{ kind: "stale_prices", price_date: "2026-10-30", age_days: 5 }] }));
    expect(line.lead).toBe("Prezzi fermi al 30/10");
    expect(line.action).toEqual({ label: "Aggiorna", refresh: "prices" });
  });
});

describe("ordinamento e testi delle card", () => {
  const a = card({ id: "a", name: "Beta", market_value: 10, todo: [{ kind: "no_target" }] });
  const b = card({ id: "b", name: "alfa", market_value: 50 });
  const c = card({ id: "c", name: "Gamma", market_value: 5, todo: [{ kind: "no_target" }] });
  it("prima chi ha da fare, poi il valore", () => {
    expect(sortCards([a, b, c], "work").map((x) => x.id)).toEqual(["a", "c", "b"]);
    expect(sortCards([a, b, c], "value").map((x) => x.id)).toEqual(["b", "a", "c"]);
    expect(sortCards([a, b, c], "name").map((x) => x.id)).toEqual(["b", "a", "c"]);
  });
  it("l'ultima operazione in una riga", () => {
    expect(lastOperation(card({}))).toBe("acquisto IEGA il 28/10/2026");
    expect(shortDate("2026-01-05")).toBe("05/01");
  });
});
