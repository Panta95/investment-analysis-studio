import { describe, expect, it } from "vitest";

import { filterOptions, normalizeForSearch } from "../components/SearchableSelect";

const OPTIONS = [
  { value: "1", label: "iShares Core MSCI World", detail: "SWDA" },
  { value: "2", label: "Amundi S&P 500", detail: "500" },
  { value: "3", label: "ETF Società Italiane", detail: "ITA" }
];

describe("normalizeForSearch", () => {
  it("abbassa il maiuscolo e toglie gli accenti", () => {
    expect(normalizeForSearch("Società")).toBe("societa");
    expect(normalizeForSearch("MSCI")).toBe("msci");
  });
});

describe("filterOptions", () => {
  it("senza query restituisce tutto", () => {
    expect(filterOptions(OPTIONS, "")).toHaveLength(3);
    expect(filterOptions(OPTIONS, "   ")).toHaveLength(3);
  });

  it("filtra sul nome, case-insensitive", () => {
    const result = filterOptions(OPTIONS, "msci");
    expect(result.map((option) => option.value)).toEqual(["1"]);
  });

  it("filtra anche sul dettaglio (simbolo)", () => {
    const result = filterOptions(OPTIONS, "swda");
    expect(result.map((option) => option.value)).toEqual(["1"]);
  });

  it("cerca ISIN e ticker alternativi senza dipendere dal nome visualizzato", () => {
    const options = [{ value: "world", label: "Fondo azionario globale", detail: "SWDA · IE00B4L5Y983", searchText: "SWDA.MI" }];
    for (const query of ["swda", "SWDA.MI", "ie00b4l5y983"]) {
      expect(filterOptions(options, query).map(option => option.value)).toEqual(["world"]);
    }
  });

  it("è accent-insensitive: 'societa' trova 'Società'", () => {
    const result = filterOptions(OPTIONS, "societa");
    expect(result.map((option) => option.value)).toEqual(["3"]);
  });

  it("nessun risultato per una query che non compare", () => {
    expect(filterOptions(OPTIONS, "zzz")).toEqual([]);
  });
});
