import { describe, expect, it } from "vitest";

import { formatCurrency, formatNumber, formatPrice, formatSignedCurrency, formatSignedPercent, signOf } from "../lib/format";

describe("format", () => {
  it("separa sempre le migliaia, anche a quattro cifre", () => {
    expect(formatCurrency(9063.03)).toBe("9.063,03\u00a0€");
    expect(formatNumber(1234.5, 1)).toBe("1.234,5");
    expect(formatPrice(1050.125)).toBe("1.050,125");
  });

  it("scrive il segno degli importi e lascia neutri zero e n.d.", () => {
    expect(formatSignedCurrency(9063.03)).toBe("+9.063,03\u00a0€");
    expect(formatSignedCurrency(-412.1)).toBe("−412,10\u00a0€");
    expect(formatSignedCurrency(0)).toBe("0,00\u00a0€");
    expect(formatSignedCurrency(-0.001)).toBe("0,00\u00a0€");
    expect(formatSignedCurrency(null)).toBe("n.d.");
    expect(formatSignedPercent(27.7)).toBe("+27,70%");
    expect(formatSignedPercent(-3.1, 1)).toBe("−3,1%");
  });

  it("dà il tono del segno", () => {
    expect(signOf(1)).toBe("gain");
    expect(signOf(-1)).toBe("loss");
    expect(signOf(0.001)).toBe("neutral");
    expect(signOf(undefined)).toBe("neutral");
  });
});
