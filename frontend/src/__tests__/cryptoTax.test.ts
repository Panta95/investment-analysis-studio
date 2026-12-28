import { describe, expect, it } from "vitest";

import { matchInfo, originText, registryLink, warningGroups } from "../routes/crypto/tax";
import type { TaxAssetRow, TaxWarning } from "../types/crypto";

const warning = (code: string, message: string, year: number): TaxWarning => ({
  operation_id: `op-${year}`, at: `${year}-06-01T10:00:00Z`, year, code, message, kind: "swap", source: "excel", source_ref: null,
});

describe("Fisco delle cripto", () => {
  it("raggruppa gli avvisi, prima le cessioni scoperte, con gli anni", () => {
    const groups = warningGroups([
      warning("crypto.cost_split_differs", "la ripartizione indicata non è il costo consumato.", 2023),
      warning("crypto.lots_short", "LP VVS-CRO ceduto oltre gli strati per 0.1; la parte scoperta ha costo zero.", 2024),
      warning("crypto.lots_short", "ATOM ceduto oltre gli strati per 0.5; la parte scoperta ha costo zero.", 2023),
    ]);
    expect(groups.map((group) => group.code)).toEqual(["crypto.lots_short", "crypto.cost_split_differs"]);
    expect(groups[0].text).toContain("2 cessioni oltre gli strati (LP VVS-CRO, ATOM)");
    expect(groups[0].years).toEqual([2023, 2024]);
  });

  it("non ripete il nome dell'origine già nel riferimento", () => {
    expect(originText("binance", "Binance-Transaction-History#366")).toBe("Binance-Transaction-History#366");
    expect(originText("excel", "Swap#113/sc00112")).toBe("Excel Swap#113/sc00112");
    expect(originText(null, null)).toBe("A mano");
  });

  it("apre il registro sull'operazione, cercata per riferimento o per id", () => {
    expect(registryLink({ operation_id: "abc", source_ref: "Swap#1" })).toBe("/crypto/operations?q=Swap%231&open=abc");
    expect(registryLink({ operation_id: "abc", source_ref: null })).toBe("/crypto/operations?q=abc&open=abc");
    expect(registryLink({ operation_id: null })).toBeNull();
  });

  it("dice perché strati e registro non tornano", () => {
    const row = { match: "unbacked", difference: "-0.034256", short: "0" } as TaxAssetRow;
    expect(matchInfo(row)).toEqual({ ok: false, label: "saldo senza strato", detail: "0,034256 nel registro senza strati" });
    expect(matchInfo({ ...row, match: "ok" }).ok).toBe(true);
    expect(matchInfo({ ...row, match: "negative", registry_quantity: "-0.276516" }).label).toBe("registro sotto zero");
  });
});
