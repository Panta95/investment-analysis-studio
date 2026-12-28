import { describe, expect, it } from "vitest";
import { fiscalIncomplete, fiscalStatus, settlementLabel } from "../lib/fiscalDisplay";
import { lossLabel } from "../components/TaxLossExplanation";
import type { FiscalEvent, FiscalSettlementDetail } from "../types/tax";

const payment = (status: FiscalSettlementDetail["status"], inline = false) => ({ status, inline }) as FiscalSettlementDetail;
const event = (payments: FiscalSettlementDetail[], incomplete = false) => ({ operative_tax: 0, settlement_details: payments, calculation_incomplete: incomplete }) as FiscalEvent;

describe("Fiscal display distinguishes amounts from settlement states", () => {
  it("keeps explicit zero withholding separate from an automatic zero", () => {
    expect(fiscalStatus(event([payment("booked", true)]))).toBe("Inclusa nell’operazione");
    expect(fiscalStatus(event([]))).toBe("Nessuna imposta dovuta");
    expect(fiscalStatus(event([], true))).toBe("Calcolo incompleto");
  });
  it("never presents a suspended zero as no tax due", () => {
    const value = event([payment("suspended")]);
    expect(fiscalIncomplete(value)).toBe(true);
    expect(fiscalStatus(value)).toBe("Addebito sospeso");
    expect(settlementLabel(payment("suspended", true))).toBe("Addebito sospeso");
    expect(fiscalStatus(event([payment("booked"), payment("pending")]))).toBe("Stati diversi");
  });
  it("names commissions only when the engine supplies that breakdown", () => {
    expect(lossLabel({ loss_components: { result: 0, fees: 6.95 } })).toBe("Minus da commissioni");
    expect(lossLabel({ loss_components: { result: 100, fees: 6.95 } })).toBe("Minus generate");
    expect(lossLabel({})).toBe("Minus generate");
  });
});
