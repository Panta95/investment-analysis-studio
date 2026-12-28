import { describe, expect, it } from "vitest";

import {
  defaultFilter, describeFilter, filterHoldings, pairFilter, partialFunds, regionTotals, sortHoldings,
  type HoldingsFilter
} from "../lib/overlap";
import type { ComparedEtf, ComparedHolding } from "../types/market";

/* Momentum (M), Semiconduttori (S), Value (V): pesi grezzi dentro ciascun ETF. */
function company(name: string, weights: Record<string, number>): ComparedHolding {
  const per_etf = Object.entries(weights).map(([card_id, weight_pct]) => ({ card_id, weight_pct }));
  return { name, etf_count: per_etf.length, per_etf };
}
const ids = ["M", "S", "V"];
const companies = [
  company("Nvidia", { M: 15, S: 50 }),
  company("Broadcom", { M: 10, S: 30, V: 2 }),
  company("Eli Lilly", { M: 75 }),
  company("ASML", { S: 20, V: 8 }),
  company("Exxon", { V: 90 })
];
const names: Record<string, string> = { M: "Momentum", S: "Semiconduttori", V: "Value" };
const names_of = (rows: ComparedHolding[]) => rows.map((row) => row.name).sort();
const states = (values: Record<string, "in" | "any" | "out">, minFunds = 1): HoldingsFilter => ({ states: values, minFunds });

describe("filterHoldings", () => {
  it("l'intersezione di due ETF ignora il terzo", () => {
    expect(names_of(filterHoldings(companies, ids, pairFilter(ids, "M", "S")))).toEqual(["Broadcom", "Nvidia"]);
  });

  it("l'intersezione a tre tiene solo chi è in tutti", () => {
    expect(names_of(filterHoldings(companies, ids, states({ M: "in", S: "in", V: "in" })))).toEqual(["Broadcom"]);
  });

  it("tutte le società di un ETF, anche quelle che negli altri non ci sono", () => {
    expect(names_of(filterHoldings(companies, ids, states({ M: "in" })))).toEqual(["Broadcom", "Eli Lilly", "Nvidia"]);
  });

  it("A senza B esclude chi sta anche in B", () => {
    expect(names_of(filterHoldings(companies, ids, states({ S: "in", M: "out", V: "any" })))).toEqual(["ASML"]);
  });

  it("in almeno due fondi è la vista di prima", () => {
    expect(names_of(filterHoldings(companies, ids, states({}, 2)))).toEqual(["ASML", "Broadcom", "Nvidia"]);
  });

  it("non chiede più fondi di quelli rimasti dopo le esclusioni", () => {
    // Minimo 3 con un fondo escluso diventerebbe una zona vuota per finta: vale 2.
    expect(names_of(filterHoldings(companies, ids, states({ V: "out" }, 3)))).toEqual(["Nvidia"]);
  });

  it("chi è escluso non conta per il minimo di fondi", () => {
    // Broadcom è in M, S e V: escluso V, resta in due, non in tre.
    expect(names_of(filterHoldings(companies, ids, states({ V: "out" }, 2)))).toEqual(["Nvidia"]);
  });
});

describe("regionTotals", () => {
  it("dice quanto pesano le società in comune in ciascun ETF, per verso", () => {
    const rows = filterHoldings(companies, ids, pairFilter(ids, "M", "S"));
    const totals = regionTotals(rows, ids);
    // Il 25% del Momentum, l'80% del Semiconduttori: la domanda di partenza.
    expect(totals.M).toEqual({ weight: 25, count: 2 });
    expect(totals.S).toEqual({ weight: 80, count: 2 });
    // Value non è nel filtro, ma il suo peso sulle stesse società si vede lo stesso.
    expect(totals.V).toEqual({ weight: 2, count: 1 });
  });
});

describe("sortHoldings", () => {
  it("ordina per peso nell'ETF scelto, chi non c'è in fondo", () => {
    const rows = sortHoldings(companies, ids, "S");
    expect(rows.map((row) => row.name).slice(0, 3)).toEqual(["Nvidia", "Broadcom", "ASML"]);
  });

  it("senza ETF scelto ordina per somma dei pesi", () => {
    expect(sortHoldings(companies, ids, null)[0].name).toBe("Exxon");
  });
});

describe("defaultFilter", () => {
  it("con due ETF parte dall'intersezione", () => {
    expect(defaultFilter(["M", "S"])).toEqual({ states: { M: "in", S: "in" }, minFunds: 1 });
  });

  it("con tre o più parte da 'in almeno due'", () => {
    expect(defaultFilter(ids)).toEqual({ states: { M: "any", S: "any", V: "any" }, minFunds: 2 });
  });
});

describe("describeFilter", () => {
  const describe_ = (filter: HoldingsFilter) => describeFilter(filter, ids, (id) => names[id]);

  it("racconta la zona a parole", () => {
    expect(describe_(pairFilter(ids, "M", "S"))).toBe("Società presenti in Momentum e in Semiconduttori");
    expect(describe_(states({ M: "in" }))).toBe("Tutte le società di Momentum");
    expect(describe_(states({ S: "in", M: "out" }))).toBe("Società di Semiconduttori che non sono in Momentum");
    expect(describe_(states({ M: "in", S: "in", V: "out" }))).toBe("Società presenti in Momentum e in Semiconduttori, ma non in Value");
    expect(describe_(states({}, 2))).toBe("Società presenti in almeno 2 fondi");
    expect(describe_(states({}, 3))).toBe("Società presenti in tutti i 3 fondi");
    expect(describe_(states({ M: "in" }, 2))).toBe("Società di Momentum presenti anche in almeno un altro fondo");
  });
});

describe("partialFunds", () => {
  it("segnala gli snapshot che non coprono il fondo intero", () => {
    const etf = (card_id: string, weight_sum: number): ComparedEtf => ({
      card_id, name: card_id, has_holdings: true, holdings_count: 10, weight_sum, unidentified_weight_pct: 0
    });
    expect(partialFunds([etf("M", 99.4), etf("S", 52)]).map((item) => item.card_id)).toEqual(["S"]);
  });
});
