import { describe, expect, it } from "vitest";
import { checkedLabel, positionPriceLabel, positionPriceLine, priceSourceLabel, priceStatusRows } from "../lib/priceTime";
import type { PositionPerformance } from "../types/wealth";

const time = (iso: string) =>
  new Date(iso).toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });

describe("data e ora dei prezzi", () => {
  it("una chiusura ha solo la data, una quotazione anche l'ora", () => {
    const close = { price_date: "2026-10-24" } as PositionPerformance;
    expect(positionPriceLabel(close)).toBe("24/10/2026");
    const live = {
      price_date: "2026-10-27",
      price_is_live: true,
      price_quoted_at: "2026-10-27T15:35:00+00:00",
    } as PositionPerformance;
    expect(positionPriceLabel(live)).toBe(
      `27/10/2026 ${time("2026-10-27T15:35:00+00:00")} · in tempo reale`,
    );
    const read = {
      price_date: "2026-10-27",
      price_is_live: true,
      price_fetched_at: "2026-10-27T15:40:00+00:00",
    } as PositionPerformance;
    expect(positionPriceLabel(read)).toContain("letto alle");
  });

  it("riassume il totale riga per riga", () => {
    const base = {
      latest_date: "2026-10-24",
      oldest_date: "2026-10-24",
      latest_is_read_time: false,
      live_count: 0,
      close_count: 3,
      lagging_count: 0,
      holdings_stale_count: 0,
      fx_dates: {},
    };
    expect(priceStatusRows(base)).toEqual([
      { label: "Prezzi", value: "chiusura del 24/10/2026" },
      { label: "Tipo", value: "3 chiusure" },
    ]);
    const rows = priceStatusRows({
      ...base,
      latest_date: "2026-10-27",
      latest_time: "2026-10-27T15:35:00+00:00",
      live_count: 12,
      lagging_count: 1,
      holdings_stale_count: 2,
      fx_dates: { USD: "2026-10-27" },
    });
    expect(rows).toEqual([
      { label: "Prezzi", value: `27/10/2026 ${time("2026-10-27T15:35:00+00:00")}` },
      { label: "Tipo", value: "12 in tempo reale · 3 alla chiusura (dal 24/10/2026)" },
      { label: "Cambi", value: "USD 27/10/2026" },
      { label: "Fermi", value: "1 posizione con il prezzo indietro rispetto alle altre", tone: "warn" },
      { label: "Sottostanti", value: "2 fondi con la composizione da aggiornare", tone: "warn" },
    ]);
  });

  it("dice che prezzo è e da dove viene", () => {
    expect(priceSourceLabel("nav", "morningstar")).toBe("NAV Morningstar");
    expect(priceSourceLabel("close", "yahoo")).toBe("chiusura Yahoo");
    expect(priceSourceLabel("quote", "yahoo", true)).toBe("Yahoo in tempo reale");
    expect(priceSourceLabel("quote", "borsaitaliana")).toBe("quotazione Borsa Italiana");
    expect(priceSourceLabel("manual", "manual")).toBe("prezzo manuale");
    expect(priceSourceLabel("close", "computed")).toBe("valore calcolato dal rendimento fisso");
    const nav = { price_date: "2026-10-24", price_kind: "nav", price_provider: "morningstar" } as PositionPerformance;
    expect(positionPriceLabel(nav)).toBe("24/10/2026 · NAV Morningstar");
  });

  it("nella riga della tabella basta l'ora di oggi, e un prezzo fermo dice da quando", () => {
    const year = new Date().getFullYear();
    const nav = { price_date: `${year}-11-05`, price_kind: "nav", price_provider: "morningstar" } as PositionPerformance;
    expect(positionPriceLine(nav)).toBe("05/11 NAV Morningstar");
    const quoted = `${year}-11-06T14:42:00+00:00`;
    const live = {
      price_date: `${year}-11-06`, price_kind: "quote", price_provider: "yahoo", price_is_live: true, price_quoted_at: quoted,
    } as PositionPerformance;
    expect(positionPriceLine(live)).toBe(`${time(quoted)} Yahoo tempo reale`);
    const stale = { price_date: `${year}-07-17`, price_kind: "close", price_provider: "yahoo", price_lag_days: 112 } as PositionPerformance;
    expect(positionPriceLine(stale)).toBe("fermo al 17/07 Yahoo");
    const old = { price_date: "2024-07-17", price_kind: "close", price_provider: "yahoo" } as PositionPerformance;
    expect(positionPriceLine(old)).toBe("17/07/2024 chiusura Yahoo");
  });

  it("dice quando le fonti sono state controllate", () => {
    const now = new Date();
    now.setHours(19, 5, 0, 0);
    expect(checkedLabel(now.toISOString())).toBe(`oggi alle ${time(now.toISOString())}`);
    const before = new Date(now);
    before.setDate(before.getDate() - 1);
    expect(checkedLabel(before.toISOString())).toBe(`ieri alle ${time(before.toISOString())}`);
    expect(checkedLabel(null)).toBe("");
  });

  it("elenca fonti, ultimo controllo e prezzi fermi per nome", () => {
    const year = new Date().getFullYear();
    const checked = new Date();
    checked.setHours(19, 5, 0, 0);
    const rows = priceStatusRows({
      latest_date: `${year}-11-05`,
      oldest_date: `${year}-07-17`,
      latest_is_read_time: false,
      live_count: 0,
      close_count: 4,
      lagging_count: 1,
      holdings_stale_count: 0,
      fx_dates: {},
      sources: [
        { provider: "morningstar", kind: "nav", is_live: false, count: 3 },
        { provider: "yahoo", kind: "close", is_live: false, count: 1 },
      ],
      checked_at: checked.toISOString(),
      oldest_checked_at: checked.toISOString(),
      lagging: [{ card_id: "c1", name: "Xtrackers", price_date: `${year}-07-17`, provider: "yahoo" }],
    });
    expect(rows.find((row) => row.label === "Fonti")?.value).toBe("3 NAV Morningstar · 1 chiusura Yahoo");
    expect(rows.find((row) => row.label === "Controllati")?.value).toBe(`oggi alle ${time(checked.toISOString())}`);
    const lagging = rows.find((row) => row.label === "Fermi");
    expect(lagging?.value).toBe("Xtrackers al 17/07");
    expect(lagging?.links).toEqual([{ label: "Xtrackers al 17/07", to: "/instruments/c1?view=prices" }]);
  });
});
