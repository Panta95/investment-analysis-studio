import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let telemetry: typeof import("../lib/telemetry");
let browser: EventTarget & { location: { pathname: string; origin: string }; setInterval: typeof setInterval };
const fetchMock = vi.fn<typeof fetch>();

beforeEach(async () => {
  vi.resetModules();
  browser = Object.assign(new EventTarget(), { location: { pathname: "/portfolios/real/private-id/imports", origin: "http://localhost" }, setInterval });
  vi.stubGlobal("window", browser);
  vi.stubGlobal("navigator", { onLine: false });
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockReset().mockResolvedValue(new Response(null, { status: 204 }));
  telemetry = await import("../lib/telemetry");
  telemetry.setDiagnosticUser("user-a");
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("browser diagnostics", () => {
  it("strips user data and deduplicates handled/global reports", async () => {
    const error = new TypeError("password=secret document=private.pdf");
    error.stack = "TypeError: secret\n at http://localhost/assets/index-AbCd.js:10:20";
    telemetry.reportClientEvent("render", error);
    telemetry.reportClientEvent("exception", error);
    vi.stubGlobal("navigator", { onLine: true });
    await telemetry.flushDiagnostics();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const payload = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(payload.events).toEqual([{ event: "render", route: "/portfolios/real/:id/imports", error_type: "TypeError", count: 1, source: "index-AbCd.js", line: 10, column: 20 }]);
    expect(JSON.stringify(payload)).not.toMatch(/secret|private/);
  });

  it("reports a failed response that never reached the app with its status only", async () => {
    telemetry.reportHttpFailure(502, "/api/portfolios/private-id");
    telemetry.reportHttpFailure(42, "/api/accounts");
    vi.stubGlobal("navigator", { onLine: true });
    await telemetry.flushDiagnostics();
    const payload = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(payload.events).toEqual([{ event: "http", route: "/api/portfolios/:id", error_type: "Unknown", count: 1, http_status: 502 }]);
  });

  it("ignores API errors and intentional cancellation", async () => {
    const api = new Error("server failure"); api.name = "ApiError";
    telemetry.reportClientEvent("handled", api);
    telemetry.reportClientEvent("rejection", new DOMException("cancelled", "AbortError"));
    vi.stubGlobal("navigator", { onLine: true });
    await telemetry.flushDiagnostics();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("bounds offline events at 50 and retries without recursion", async () => {
    for (let i = 0; i < 70; i++) telemetry.reportClientEvent("warning", undefined, "/api/cards", undefined, i + 1);
    vi.stubGlobal("navigator", { onLine: true });
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await telemetry.flushDiagnostics();
    await telemetry.flushDiagnostics();
    await telemetry.flushDiagnostics();
    await telemetry.flushDiagnostics();
    await telemetry.flushDiagnostics();
    expect(fetchMock).toHaveBeenCalledTimes(4);
    const batches = fetchMock.mock.calls.map(call => JSON.parse(String(call[1]?.body)).events);
    expect(batches.map(batch => batch.length)).toEqual([20, 20, 20, 10]);
    expect(batches[1][0].count).toBe(21);
  });

  it("drops queued events on logout/user change", async () => {
    telemetry.reportClientEvent("handled", new Error("private"));
    telemetry.setDiagnosticUser("user-b");
    vi.stubGlobal("navigator", { onLine: true });
    await telemetry.flushDiagnostics();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not turn response warning strings into browser failures", async () => {
    const { rawRequest } = await import("../api/http");
    vi.stubGlobal("navigator", { onLine: true });
    fetchMock.mockResolvedValueOnce(Response.json({ warnings: ["SECRET warning"] }));
    await rawRequest("/api/cards");
    await telemetry.flushDiagnostics();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("captures global failures and reconnects", async () => {
    vi.useFakeTimers();
    telemetry.installDiagnostics();
    const event = Object.assign(new Event("unhandledrejection"), { reason: new RangeError("private") });
    browser.dispatchEvent(event);
    vi.stubGlobal("navigator", { onLine: true });
    browser.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body)).events[0].event).toBe("rejection");
    vi.clearAllTimers();
  });
});
