import { describe, expect, it } from "vitest";

import { formatBlock, formatQuantity, formatUsd, satoshiToBtc, shortAddress } from "../routes/crypto/format";
import { summarizeRefresh } from "../routes/crypto/refreshSummary";

describe("quantità delle cripto", () => {
  it("scrive all'italiana senza perdere le cifre intere", () => {
    expect(formatQuantity("1234567.5")).toBe("1.234.567,5");
    expect(formatQuantity("0.21235817")).toBe("0,21235817");
    expect(formatQuantity("10")).toBe("10");
  });

  it("tronca oltre gli otto decimali, senza zeri in coda", () => {
    expect(formatQuantity("2.150300000000000001")).toBe("2,1503");
    expect(formatQuantity("")).toBe("n.d.");
  });

  it("non scrive «−0» per un residuo negativo sotto l'ottavo decimale", () => {
    expect(formatQuantity("-0.0000000001")).toBe("0");
    expect(formatQuantity("-0.00188617")).toBe("−0,00188617");
    expect(formatQuantity("-12")).toBe("−12");
  });

  it("dà quattro decimali ai prezzi sotto il dollaro", () => {
    expect(formatUsd(0.04779)).toBe("0,0478 $");
    expect(formatUsd(73968)).toBe("73.968,00 $");
  });
});

describe("esito dell'aggiornamento dei prezzi", () => {
  it("dice cosa è arrivato e cosa no", () => {
    const text = summarizeRefresh({
      assets: [{ asset_id: "a", symbol: "BTC", series: [
        { provider: "yahoo", symbol: "BTC-USD", role: "in_use", status: "updated" },
        { provider: "coingecko", symbol: "bitcoin", role: "control", status: "error" },
      ] }],
      quotes: { status: "updated", count: 1 },
      fx: { status: "unchanged" },
    });
    expect(text).toBe("Prezzi: 1 serie aggiornata, 1 prezzi correnti. Non riuscite: BTC (CoinGecko); resta la cache.");
  });
});

describe("letture dalle chain", () => {
  it("converte i satoshi senza passare dai decimali binari", () => {
    expect(satoshiToBtc(12_345_678)).toBe("0.12345678");
    expect(satoshiToBtc(250_000_000)).toBe("2.5");
    expect(satoshiToBtc(1)).toBe("0.00000001");
    expect(satoshiToBtc(100_000_000)).toBe("1");
  });

  it("accorcia gli indirizzi e separa le migliaia dei blocchi", () => {
    expect(shortAddress("0x1234567890abcdef1234567890abcdef12345678")).toBe("0x1234…5678");
    expect(shortAddress("bc1q")).toBe("bc1q");
    expect(formatBlock("975437")).toBe("975.437");
    expect(formatBlock(null)).toBe("n.d.");
  });
});
