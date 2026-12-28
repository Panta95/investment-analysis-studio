import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const browser = new EventTarget();
const fetchMock = vi.fn<typeof fetch>();
let http: typeof import("../api/http");
let refresh: typeof import("../api/refresh");
beforeAll(async () => {
  vi.stubGlobal("window", browser);
  vi.stubGlobal("fetch", fetchMock);
  http = await import("../api/http");
  refresh = await import("../api/refresh");
});
beforeEach(() => fetchMock.mockReset());
afterAll(() => vi.unstubAllGlobals());

describe("diagnostic request references", () => {
  it("preserves the backend reference in an HTTP error", async () => {
    fetchMock.mockResolvedValue(Response.json({ detail: "Errore" }, { status: 500, headers: { "X-Request-ID": "request-a" } }));
    await expect(http.request("/api/example")).rejects.toMatchObject({ requestId: "request-a", status: 500 });
  });

  it("links a partial streaming failure to its operation", async () => {
    const listener = vi.fn();
    browser.addEventListener(http.DIAGNOSTIC_ERROR_EVENT, listener);
    try {
      fetchMock.mockResolvedValue(new Response([
        JSON.stringify({ event: "item", status: "updated", error_count: 1, operation_id: "operation-a" }),
        JSON.stringify({ event: "done", results: [], summary: { total: 1, errors: 1 } })
      ].join("\n"), { headers: { "X-Request-ID": "request-b" } }));
      await refresh.streamRefresh({ scope: {} }, () => {});
      expect(listener).toHaveBeenCalledTimes(1);
      expect(listener.mock.calls[0][0].detail).toBe("operation-a");
    } finally { browser.removeEventListener(http.DIAGNOSTIC_ERROR_EVENT, listener); }
  });

  it("retains the reference when a stream ends without its summary", async () => {
    fetchMock.mockResolvedValue(new Response('{"event":"start","total":1,"labels":[]}\n', { headers: { "X-Request-ID": "request-c" } }));
    await expect(refresh.streamRefresh({ scope: {} }, () => {})).rejects.toMatchObject({ requestId: "request-c", status: 0 });
  });

  it("preserves intentional cancellation instead of converting it to a backend error", async () => {
    const controller = new AbortController();
    const abort = new DOMException("Annullato", "AbortError");
    fetchMock.mockResolvedValue(new Response(new ReadableStream({
      start(stream) { controller.abort(abort); stream.error(abort); }
    })));
    await expect(refresh.streamRefresh({ scope: {} }, () => {}, controller.signal)).rejects.toBe(abort);
  });
});
