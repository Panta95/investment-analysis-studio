import { describe, expect, it } from "vitest";

import {
  buildMarkers,
  MARKER_MAX_RADIUS,
  MARKER_MIN_RADIUS,
  ChartMarker,
  indexForDate,
  markerRadius,
  placeMarkers
} from "../components/charts/tradeMarkers";

function marker(date: string, amount: number): ChartMarker {
  return {
    key: date,
    date,
    kind: "buy",
    value: 100,
    amount,
    title: date,
    rows: []
  };
}

describe("markerRadius", () => {
  it("scala l'area, non il raggio: un importo quadruplo cresce il doppio", () => {
    // L'occhio confronta le superfici. Sopra il minimo, il raggio deve seguire la
    // radice dell'importo: quadruplicare la spesa raddoppia il raggio in eccesso.
    const full = markerRadius(400, 400) - MARKER_MIN_RADIUS;
    const quarter = markerRadius(100, 400) - MARKER_MIN_RADIUS;
    expect(full / quarter).toBeCloseTo(2, 10);
  });

  it("il piu' grande arriva al massimo, e niente lo supera", () => {
    expect(markerRadius(400, 400)).toBe(MARKER_MAX_RADIUS);
    expect(markerRadius(900, 400)).toBe(MARKER_MAX_RADIUS);
  });

  it("un acquisto piccolo resta visibile invece di sparire", () => {
    expect(markerRadius(0.01, 100000)).toBeGreaterThanOrEqual(MARKER_MIN_RADIUS);
    expect(markerRadius(0, 100)).toBe(MARKER_MIN_RADIUS);
    expect(markerRadius(50, 0)).toBe(MARKER_MIN_RADIUS);
  });
});

describe("indexForDate", () => {
  const dates = ["2026-01-05", "2026-01-10", "2026-01-15"];

  it("aggancia una data esatta al suo punto", () => {
    expect(indexForDate(dates, "2026-01-10")).toBe(1);
  });

  it("un giorno senza quotazione si aggancia alla prima successiva", () => {
    expect(indexForDate(dates, "2026-01-11")).toBe(2);
  });

  it("prima dell'inizio della serie si aggancia al primo punto", () => {
    expect(indexForDate(dates, "2025-12-31")).toBe(0);
  });

  it("dopo la fine della serie non c'e' niente a cui agganciarsi", () => {
    expect(indexForDate(dates, "2026-02-01")).toBeNull();
    expect(indexForDate([], "2026-01-10")).toBeNull();
  });
});

describe("placeMarkers", () => {
  const dates = ["2026-01-05", "2026-01-10", "2026-01-15"];

  it("posiziona i marker e li scala sull'importo piu' grande", () => {
    const placed = placeMarkers([marker("2026-01-05", 250), marker("2026-01-15", 1000)], dates);
    expect(placed.map((item) => item.index)).toEqual([0, 2]);
    expect(placed[1].radius).toBe(MARKER_MAX_RADIUS);
    expect(placed[1].radius - MARKER_MIN_RADIUS).toBeCloseTo(
      (placed[0].radius - MARKER_MIN_RADIUS) * 2,
      10
    );
  });

  it("scarta i marker che cadono fuori dalla serie", () => {
    const placed = placeMarkers([marker("2026-03-01", 100)], dates);
    expect(placed).toEqual([]);
  });
});

describe("pallini da trade-history", () => {
  it("acquisti col colore del lotto, vendite neutre, dividendi e split senza area", () => {
    const markers = buildMarkers({
      currency: "EUR",
      trades: [
        { id: "a", portfolio_id: "p", date: "2026-01-05", type: "buy", quantity: 10, price: 100, amount: 1000, lot_return_pct: 5 },
        { id: "b", portfolio_id: "p", date: "2026-02-05", type: "buy", quantity: 10, price: 120, amount: 1200, lot_return_pct: -3 },
        { id: "c", portfolio_id: "p", date: "2026-03-05", type: "sell", quantity: 5, price: 110, amount: 550, lot_return_pct: null },
      ],
      dividends: [{ date: "2026-02-10", amount: 12, amount_eur: 12 }],
      splits: [{ date: "2026-01-20", ratio: 2 }],
    } as unknown as Parameters<typeof buildMarkers>[0]);
    expect(markers.map((item) => [item.kind, item.tone ?? null])).toEqual([
      ["split", null], ["dividend", null], ["buy", "gain"], ["buy", "loss"], ["sell", "neutral"],
    ]);
    expect(markers.find((item) => item.kind === "sell")?.title).toBe("Vendita del 05/03/2026");
  });
});
