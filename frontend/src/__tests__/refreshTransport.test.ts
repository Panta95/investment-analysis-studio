import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { installMutationBridge } from "../history/bridge";

const browser = new EventTarget();
const fetchMock = vi.fn<typeof fetch>();
let http: typeof import("../api/http");
let streamRefresh: typeof import("../api/refresh").streamRefresh;
beforeAll(async () => {
  vi.stubGlobal("window", browser);
  vi.stubGlobal("fetch", fetchMock);
  http = await import("../api/http");
  ({ streamRefresh } = await import("../api/refresh"));
});
beforeEach(() => fetchMock.mockReset());
afterAll(() => vi.unstubAllGlobals());
const bridge = (userId: string) => installMutationBridge({ userId, mutate: async () => { throw new Error("Unused mutation"); } });
const done = { event: "done", results: [], summary: { total: 0, updated: 0, skipped: 0, unchanged: 0, errors: 0 } };

describe("authenticated refresh stream", () => {
  it("sends the expected user and rejects another user's response", async () => {
    const remove = bridge("first");
    const changed = vi.fn(); browser.addEventListener(http.AUTH_CHANGED_EVENT, changed);
    try {
      fetchMock.mockResolvedValue(new Response(JSON.stringify(done), { headers: { "X-Authenticated-User": "second" } }));
      await expect(streamRefresh({ scope: {} }, vi.fn())).rejects.toMatchObject({ name: "AbortError" });
      expect(fetchMock.mock.calls[0][1]?.headers).toMatchObject({ "X-Expected-User": "first" });
      expect(changed).toHaveBeenCalledTimes(1);
    } finally { remove(); browser.removeEventListener(http.AUTH_CHANGED_EVENT, changed); }
  });

  it("discards buffered events and cancels the reader after a session change", async () => {
    const remove = bridge("first");
    let removeNext = () => {};
    const cancel = vi.fn();
    const events: unknown[] = [];
    fetchMock.mockResolvedValue(new Response(new ReadableStream({
      start(controller) { controller.enqueue(new TextEncoder().encode(`${JSON.stringify({ event: "start", total: 0, labels: [] })}\n${JSON.stringify(done)}\n`)); },
      cancel
    })));
    try {
      await expect(streamRefresh({ scope: {} }, event => {
        events.push(event); remove(); removeNext = bridge("second");
      })).rejects.toMatchObject({ name: "AbortError" });
      expect(events).toHaveLength(1);
      expect(cancel).toHaveBeenCalledTimes(1);
    } finally { remove(); removeNext(); }
  });

  it("an obsolete 401 does not log out the new session", async () => {
    const remove = bridge("first");
    let resolve!: (value: Response) => void;
    fetchMock.mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const unauthorized = vi.fn(); browser.addEventListener(http.UNAUTHORIZED_EVENT, unauthorized);
    const promise = streamRefresh({ scope: {} }, vi.fn());
    remove(); const removeNext = bridge("second");
    try {
      resolve(Response.json({ detail: "Expired" }, { status: 401 }));
      await expect(promise).rejects.toMatchObject({ name: "AbortError" });
      expect(unauthorized).not.toHaveBeenCalled();
    } finally { removeNext(); browser.removeEventListener(http.UNAUTHORIZED_EVENT, unauthorized); }
  });

  it("aborts a pending read without publishing more events or diagnostics", async () => {
    const controller = new AbortController();
    const cancel = vi.fn();
    const events = vi.fn(() => controller.abort());
    fetchMock.mockResolvedValue(new Response(new ReadableStream({
      start(stream) { stream.enqueue(new TextEncoder().encode('{"event":"start","total":1,"labels":[]}\n')); }, cancel
    })));
    await expect(streamRefresh({ scope: {} }, events, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(events).toHaveBeenCalledTimes(1);
    expect(cancel).toHaveBeenCalledTimes(1);
  });
});
