import { afterEach, describe, expect, it, vi } from "vitest";

import {
  daysInMonth,
  formatIsoDateParts,
  isoDateDaysAgo,
  parseIsoDate,
  shiftIsoDate,
  todayIsoDate
} from "../lib/dates";

afterEach(() => {
  vi.useRealTimers();
});

describe("todayIsoDate", () => {
  it("usa la data locale, non quella UTC", () => {
    // 00:30 del 15 marzo in Italia (UTC+1) = 23:30 UTC del 14 marzo.
    // toISOString() direbbe "ieri"; l'helper deve dire 15 marzo locale.
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 2, 15, 0, 30, 0));
    expect(todayIsoDate()).toBe("2026-03-15");
  });

  it("produce il formato YYYY-MM-DD con lo zero davanti", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 0, 5, 12, 0, 0));
    expect(todayIsoDate()).toBe("2026-01-05");
  });
});

describe("shiftIsoDate", () => {
  it("riporta il giorno dentro il mese quando si scala di mesi", () => {
    expect(shiftIsoDate("2026-03-31", { months: 1 })).toBe("2026-02-28");
  });

  it("gestisce il 29 febbraio scalando di anni", () => {
    expect(shiftIsoDate("2024-02-29", { years: 1 })).toBe("2023-02-28");
  });

  it("scala di giorni attraversando il cambio di mese", () => {
    expect(shiftIsoDate("2026-03-02", { days: 5 })).toBe("2026-02-25");
  });

  it("scala di mesi attraversando il cambio di anno", () => {
    expect(shiftIsoDate("2026-01-15", { months: 3 })).toBe("2025-10-15");
  });
});

describe("isoDateDaysAgo", () => {
  it("torna indietro dei giorni richiesti dalla data locale", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 6, 16, 0, 15, 0));
    expect(isoDateDaysAgo(0)).toBe("2026-07-16");
    expect(isoDateDaysAgo(16)).toBe("2026-06-30");
  });
});

describe("parseIsoDate / formatIsoDateParts / daysInMonth", () => {
  it("sono coerenti tra loro", () => {
    const parts = parseIsoDate("2026-02-07");
    expect(parts).toEqual({ year: 2026, month: 2, day: 7 });
    expect(formatIsoDateParts(parts.year, parts.month, parts.day)).toBe("2026-02-07");
    expect(daysInMonth(2024, 2)).toBe(29);
    expect(daysInMonth(2026, 2)).toBe(28);
  });
});
