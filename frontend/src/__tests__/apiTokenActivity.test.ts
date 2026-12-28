import { describe, expect, it } from "vitest";
import { groupActivity } from "../lib/assistantAccess";
import type { ApiTokenActivity } from "../types/auth";

const write = (at: string, extra: Partial<ApiTokenActivity> = {}): ApiTokenActivity => ({
  token_id: "t1", token_name: "Claude", at, kind: "write", area: "patrimonio",
  method: "POST", path: null, status: 200, reason: null, ...extra,
});

describe("registro dei token", () => {
  it("le richieste uguali dello stesso minuto diventano una riga con il conteggio", () => {
    const rows = [write("2026-11-27T11:39:50"), write("2026-11-27T11:39:20"), write("2026-11-27T11:39:01")];
    expect(groupActivity(rows).map((row) => row.count)).toEqual([3]);
  });

  it("minuto, esito, area o percorso diversi restano righe distinte", () => {
    const rows = [
      write("2026-11-27T11:40:00"),
      write("2026-11-27T11:39:59"),
      write("2026-11-27T11:39:58", { status: 422 }),
      write("2026-11-27T11:39:57", { area: "import" }),
      write("2026-11-27T11:39:56", { path: "/api/accounts" }),
    ];
    expect(groupActivity(rows).map((row) => row.count)).toEqual([1, 1, 1, 1, 1]);
  });

  it("raggruppa solo righe consecutive", () => {
    const rows = [write("2026-11-27T11:39:30"), write("2026-11-27T11:39:20", { method: "DELETE" }), write("2026-11-27T11:39:10")];
    expect(groupActivity(rows).map((row) => row.count)).toEqual([1, 1, 1]);
  });
});
