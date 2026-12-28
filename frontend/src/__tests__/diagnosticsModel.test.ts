import { describe, expect, it } from "vitest";

import { EMPTY_FILTERS, eventTime, filtersQuery, formatUptime, issueSource, parseDiagnosticsTab, slotHour } from "../routes/diagnostics/model";
import type { DiagnosticIssue } from "../api/diagnostics";

describe("diagnostics model", () => {
  it("opens the event log for a linked reference without a tab", () => {
    expect(parseDiagnosticsTab(null, null)).toBe("problemi");
    expect(parseDiagnosticsTab(null, "abc")).toBe("eventi");
    expect(parseDiagnosticsTab("problemi", "abc")).toBe("problemi");
    expect(parseDiagnosticsTab("sistema", null)).toBe("sistema");
    expect(parseDiagnosticsTab("altro", null)).toBe("problemi");
  });

  it("builds the shared filter query", () => {
    const now = Date.UTC(2026, 10, 4, 12, 0, 0);
    const query = filtersQuery({ ...EMPTY_FILTERS, period: "1", level: "ERROR", reference: " op-1 ", group: { id: "g", title: "t" } }, now);
    expect(query.get("since")).toBe("2026-11-04T11:00:00.000Z");
    expect(query.get("level")).toBe("ERROR");
    expect(query.get("reference")).toBe("op-1");
    expect(query.get("group")).toBe("g");
    expect(filtersQuery({ ...EMPTY_FILTERS, period: "all" }).has("since")).toBe(false);
  });

  it("names the source of a problem without card identifiers", () => {
    const issue = { provider: "morningstar", category: "providers", activity: "holdings", entity_type: "card", entity_id: "c1" } as DiagnosticIssue;
    expect(issueSource(issue)).toBe("Morningstar · holdings");
    expect(issueSource({ ...issue, provider: null, category: "imports", activity: null, entity_type: "document", entity_id: "doc.pdf" })).toBe("Importazioni · doc.pdf");
  });

  it("formats uptime, event times and hour slots", () => {
    expect(formatUptime(12 * 60)).toBe("12 minuti");
    expect(formatUptime(3600 + 5 * 60)).toBe("1 ora, 5 minuti");
    expect(formatUptime(3 * 86400 + 8 * 3600)).toBe("3 giorni, 8 ore");
    const now = new Date(2026, 10, 4, 17, 30);
    expect(eventTime(new Date(2026, 10, 4, 17, 0, 6).toISOString(), now)).toBe("17:00:06");
    expect(eventTime(new Date(2026, 10, 3, 9, 5, 0).toISOString(), now)).toBe("03/11 09:05:00");
    expect(slotHour(23, now)).toBe("17:00");
    expect(slotHour(0, now)).toBe("18:00");
  });
});
