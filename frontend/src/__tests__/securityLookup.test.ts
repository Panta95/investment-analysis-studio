import { afterAll, describe, expect, it, vi } from "vitest";
import { mergeSecurityDraft, normalizedSecurityIsin, securityDraftPayload } from "../routes/instrument-create/useSecurityLookup";
import { EMPTY_BOND_FORM } from "../routes/instrument-create/model";
import type { InstrumentCardDraft } from "../types/instrument";

vi.hoisted(() => vi.stubGlobal("window", {}));
afterAll(() => vi.unstubAllGlobals());

const draft: InstrumentCardDraft = {
  primary_identifier: "IT0005514473", primary_identifier_type: "isin", isin: "IT0005514473",
  instrument_type: "bond", name: "BTP 3,50%", coupon_rate: 3.5, maturity_date: "2026-01-15",
  currency: "EUR", status: "active", morningstar_item_range: 0,
  raw_sources: { mef: { as_of: "2024-01-31" } }, missing_fields: [], warnings: []
};

describe("anteprima obbligazioni", () => {
  it("preserva le correzioni manuali, anche uno zero e un campo svuotato", () => {
    const form = { ...EMPTY_BOND_FORM, isin: draft.isin!, name: "Nome mio", coupon_rate: "0", currency: "" };
    const result = mergeSecurityDraft(form, draft, new Set(["name", "coupon_rate", "currency"]));
    expect(result.name).toBe("Nome mio");
    expect(result.coupon_rate).toBe("0");
    expect(result.currency).toBe("");
    expect(result.maturity_date).toBe("2026-01-15");
  });
  it("salva la provenienza ma non trasferisce bozze appartenenti ad altri ISIN", () => {
    expect(securityDraftPayload(draft, "IT0005425233")).toEqual({});
    const payload = securityDraftPayload(draft, " it-0005514473 ");
    expect(payload.raw_sources).toEqual(draft.raw_sources);
    expect(payload).not.toHaveProperty("missing_fields");
    expect(normalizedSecurityIsin(" it-0005514473 ")).toBe("IT0005514473");
  });
});
