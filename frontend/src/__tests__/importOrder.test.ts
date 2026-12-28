import { describe, expect, it } from "vitest";
import type { ImportRow } from "../api/brokerImports";
import { chronological, executionLabel } from "../lib/importOrder";

const row = (id: string, trade_date?: string, execution_time?: string, type = "sell") =>
  ({ id, payload: { trade_date, type }, source: { execution_time, details: {}, payload: {}, source_kind: "pdf" } }) as unknown as ImportRow;

describe("import rows order", () => {
  it("shows the oldest first, whatever the upload order", () => {
    const rows = [
      row("late", "2026-09-21", "10:00:00"),
      row("undated"),
      row("early-afternoon", "2026-08-10", "15:00:00"),
      row("early-morning", "2026-08-10", "09:30:00"),
      row("same-day-sell", "2026-08-06"),
      row("same-day-buy", "2026-08-06", undefined, "buy"),
    ];
    expect(chronological(rows).map(r => r.id)).toEqual(["undated", "same-day-buy", "same-day-sell", "early-morning", "early-afternoon", "late"]);
    expect(rows[0].id).toBe("late");
  });
  it("labels the fill or the aggregated order", () => {
    const part = (broker_id: string, execution_time: string) => ({ broker_id, execution_time });
    expect(executionLabel({ source: { broker_id: "62211009002609", execution_time: "10:09:00.356" } } as unknown as ImportRow)).toBe("Eseguito 62211009002609 · ore 10:09:00");
    expect(executionLabel({ source: { broker_order: "396609358", order_executions: [part("b", "10:09:05.1"), part("a", "10:09:00.3")] } } as unknown as ImportRow)).toBe("Ordine 396609358 · 2 eseguiti ore 10:09:00–10:09:05");
    expect(executionLabel({ source: {} } as unknown as ImportRow)).toBe("");
  });
});
