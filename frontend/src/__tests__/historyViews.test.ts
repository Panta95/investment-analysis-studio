import { describe, expect, it } from "vitest";
import { capitalReturnRows, gainRows, HISTORY_PERIODS, historyPeriods, lastValue, periodStart, returnRows, tradeHistoryRange, tradePeriods } from "../lib/historyViews";
import type { PortfolioHistoryPoint } from "../types/wealth";

const point = (
  date: string,
  value_eur: number,
  net_invested_eur: number,
  twr_index: number | null,
  dividends_eur = 0,
): PortfolioHistoryPoint => ({ date, value_eur, net_invested_eur, dividends_eur, twr_index });

describe("finestre dell'andamento", () => {
  it("calcola l'inizio di ogni periodo, YTD dal primo gennaio", () => {
    const today = "2026-10-27";
    const starts = Object.fromEntries(
      HISTORY_PERIODS.map((period) => [period.key, periodStart(period.key, today)]),
    );
    expect(starts).toEqual({
      "1m": "2026-09-27",
      "3m": "2026-07-27",
      "6m": "2026-04-27",
      ytd: "2026-01-01",
      "1y": "2025-10-27",
      "3y": "2023-10-27",
      "5y": "2021-10-27",
      max: undefined,
    });
  });

  it("per la quotazione \"Max\" chiede tutta la storia, mai meno di 5A", () => {
    expect(tradeHistoryRange("max", "2026-10-27")).toEqual({ allHistory: true });
    expect(tradeHistoryRange("5y", "2026-10-27")).toEqual({ start: "2021-10-27" });
  });

  it("\"Operazioni\" lascia scegliere all'endpoint: dalla prima operazione", () => {
    expect(tradeHistoryRange("trades", "2026-10-27")).toEqual({});
  });

  it("offre \"Operazioni\" solo a chi ha operato, dopo Max", () => {
    expect(tradePeriods(false, ["5y", "max"]).map((period) => period.label)).toEqual(["5A", "Max"]);
    expect(tradePeriods(true, ["5y", "max"]).map((period) => period.label)).toEqual(["5A", "Max", "Operazioni"]);
  });

  it("sceglie alcune finestre lasciandole nell'ordine di sempre", () => {
    expect(historyPeriods(["max", "1m", "5y"]).map((period) => period.label)).toEqual(["1M", "5A", "Max"]);
  });
});

describe("viste senza i salti dei versamenti", () => {
  // Il 2 si compra per 9.000: il valore salta, rendimento e guadagno no.
  const points = [
    point("2026-01-01", 1000, 1000, 100),
    point("2026-01-02", 10100, 10000, 101),
    point("2026-01-03", 10200, 10000, 102, 50),
  ];

  it("il rendimento parte da zero e segue l'indice TWR", () => {
    expect(returnRows(points, "R")).toEqual([
      { date: "2026-01-01", R: 0 },
      { date: "2026-01-02", R: 1 },
      { date: "2026-01-03", R: 2 },
    ]);
  });

  it("il guadagno parte da zero e include i dividendi", () => {
    expect(gainRows(points, "G")).toEqual([
      { date: "2026-01-01", G: 0 },
      { date: "2026-01-02", G: 100 },
      { date: "2026-01-03", G: 250 },
    ]);
  });

  it("senza indice non c'e' rendimento da mostrare", () => {
    expect(returnRows([point("2026-01-01", 1000, 1000, null)], "R")).toEqual([]);
  });
});

describe("rendimento sul capitale", () => {
  it("pesa i versamenti per il tempo in cui sono stati investiti", () => {
    // 1.000 € per 10 giorni, poi altri 9.000 € a meta' periodo; +200 € di guadagno.
    const points = [
      point("2026-01-01", 1000, 1000, 100),
      point("2026-01-06", 10000, 10000, 100),
      point("2026-01-11", 10200, 10000, 102),
    ];
    const rows = capitalReturnRows(points, "C");
    // Capitale medio: 1.000 per 10 giorni + 9.000 per 5 giorni = 5.500.
    expect(rows.at(-1)?.C).toBeCloseTo((200 / 5500) * 100, 2);
    expect(rows[0].C).toBe(0);
    expect(lastValue(rows, "C")).toBeCloseTo(3.64, 2);
  });

  it("un acquisto non e' un rendimento", () => {
    const rows = capitalReturnRows(
      [point("2026-01-01", 1000, 1000, 100), point("2026-01-02", 101000, 101000, 100)],
      "C",
    );
    expect(rows.at(-1)?.C).toBe(0);
  });
});
