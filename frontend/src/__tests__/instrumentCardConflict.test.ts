import { describe, expect, it } from "vitest";

import { parseInstrumentCardConflict } from "../lib/instrumentCardConflict";

describe("instrument card conflicts", () => {
  it("parses the structured 409 used by the create flow", () => {
    const conflict = parseInstrumentCardConflict(409, {
      code: "same_instrument_other_listing",
      message: "Conferma richiesta",
      existing_cards: [
        {
          id: "card-1",
          name: "MSCI World",
          exchange: "XMIL",
          currency: "EUR",
          canonical_symbol: "SWDA"
        }
      ],
      requested_listing: { exchange: "XLON", currency: "USD" }
    });

    expect(conflict?.code).toBe("same_instrument_other_listing");
    expect(conflict?.existing_cards[0].canonical_symbol).toBe("SWDA");
  });

  it("does not mistake ordinary errors for a creation conflict", () => {
    expect(parseInstrumentCardConflict(400, { code: "exact_listing_exists" })).toBeNull();
    expect(parseInstrumentCardConflict(409, { code: "unknown", message: "x" })).toBeNull();
  });
});
