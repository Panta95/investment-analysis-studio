import { describe, expect, it } from "vitest";

import { accruedLabel, splitIncome } from "../components/ui/ResultLedger";

describe("splitIncome", () => {
  it("tiene il rateo fuori dalle cedole: incassate positive anche con un rateo più grande", () => {
    // 2 cedole da 30,63 nette e una da 444, con 697,25 di rateo pagato su un
    // acquisto che la cedola non l'ha ancora staccata: la vecchia riga "Cedole"
    // diceva -192.
    const income = splitIncome({ dividends: 505.26 + 12, coupons: 505.26, accrued_interest: 697.25 });
    expect(income.coupons).toBe(505.26);
    expect(income.accrued).toBe(697.25);
    expect(income.dividends).toBe(12);
    expect(income.couponsNet).toBe(-191.99);
  });

  it("senza obbligazioni non c'è rateo", () => {
    expect(splitIncome({ dividends: 40 })).toEqual({ coupons: 0, accrued: 0, dividends: 40, couponsNet: 0 });
  });

  it("dice se il rateo è stato pagato comprando o incassato vendendo", () => {
    expect(accruedLabel(10)).toBe("Rateo pagato all'acquisto");
    expect(accruedLabel(-3)).toBe("Rateo incassato alla vendita");
  });
});
