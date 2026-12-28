import { beforeAll, afterAll, describe, expect, it, vi } from "vitest";
import { historyShortcut } from "../history/shortcuts";
import { mutationScope } from "../history/bridge";
import type { HistoryState } from "../history/types";
let HistoryStore: typeof import("../history/store").HistoryStore;
let ApiError: typeof import("../api/http").ApiError;
beforeAll(async () => {
  vi.stubGlobal("window", new EventTarget());
  ({ HistoryStore } = await import("../history/store"));
  ({ ApiError } = await import("../api/http"));
});
afterAll(() => vi.unstubAllGlobals());
const state = (revision = 0, id = "one", operation: "insert" | "delete" = "insert"): HistoryState => ({
  revision, can_undo: true, can_redo: false,
  undo_action: { id, kind: "movement", operation, label: `Movimento ${id}`, state: "applied", created_at: "2026-10-03T10:00:00Z", resources: { account_ids: ["account"], portfolio_ids: [], card_ids: [] } },
  redo_action: null, undo_unavailable: null, redo_unavailable: { code: "history_empty", message: "Vuota" },
  limits: { max_actions: 100, retention_days: 30 }, actions: []
});
const mutation = { method: "POST", body: '{"amount":10}' };
const path = "/api/accounts/account/movements";
function fixture() {
  let current = state(); let calls: { path: string; options?: RequestInit }[] = [];
  let mutationResult: unknown = { id: "saved" };
  let mutationFailure: unknown;
  const send = vi.fn(async (url: string, options?: RequestInit) => {
    calls.push({ path: url, options });
    if (url === "/api/history") return current;
    if (mutationFailure) throw mutationFailure;
    return mutationResult;
  });
  let sequence = 0;
  const store = new HistoryStore(send as never, () => `key-${++sequence}`);
  return { store, calls, send, setState: (next: HistoryState) => { current = next; }, fail: (error: unknown) => { mutationFailure = error; }, result: (next: unknown) => { mutationResult = next; } };
}

describe("history transport and saved actions", () => {
  it("classifies supported writes without recording reads, analyses or notes", () => {
    expect(mutationScope(path, "POST")).toBe("supported");
    expect(mutationScope("/api/accounts/transfers/group", "DELETE")).toBe("supported");
    expect(mutationScope("/api/portfolios/model", "PATCH")).toBe("supported");
    expect(mutationScope("/api/portfolios", "POST")).toBe("external");
    expect(mutationScope("/api/construction/models", "POST")).toBe("external");
    for (const url of ["/api/cards/card/notes", "/api/analysis/compare", "/api/portfolios/p/prices/refresh", "/api/groups"]) expect(mutationScope(url, "POST")).toBeNull();
    expect(mutationScope(path)).toBeNull();
  });
  it("uses the observed revision and a distinct key for each intentional write", async () => {
    const f = fixture(); await f.store.refresh();
    await f.store.mutate(path, mutation); await f.store.mutate(path, mutation);
    const writes = f.calls.filter(c => c.path === path);
    expect(writes.map(c => c.options?.headers)).toEqual([
      { "Idempotency-Key": "key-1", "X-History-Revision": "0" }, { "Idempotency-Key": "key-2", "X-History-Revision": "0" }
    ]);
    expect(f.calls.filter(c => c.path === "/api/history")).toHaveLength(3);
  });
  it("a lost response retries exactly the original key, body and revision", async () => {
    const f = fixture(); await f.store.refresh(); f.fail(new TypeError("Risposta persa"));
    await expect(f.store.mutate(path, mutation)).rejects.toThrow();
    f.setState(state(3)); await f.store.refresh();
    await expect(f.store.mutate(path, { ...mutation, body: '{"amount":20}' })).rejects.toThrow("precedente");
    f.fail(null); await f.store.mutate(path, mutation);
    const writes = f.calls.filter(c => c.path === path);
    expect(writes).toHaveLength(2); expect(writes[1]).toEqual(writes[0]);
    expect(f.store.snapshot().pending).toBe(false);
  });
  it("validation failure frees the key; conflicts never resubmit with a fresh revision", async () => {
    const f = fixture(); await f.store.refresh(); f.fail(new ApiError("Cambiata", 409));
    await expect(f.store.mutate(path, mutation)).rejects.toThrow("Cambiata");
    expect(f.calls.filter(c => c.path === path)).toHaveLength(1);
    expect(f.store.snapshot().pending).toBe(false);
    f.fail(null); await f.store.mutate(path, mutation);
    expect(f.calls.filter(c => c.path === path)[1].options?.headers).toMatchObject({ "Idempotency-Key": "key-2" });
  });
  it("keeps the mutation response even when refreshing the history fails", async () => {
    const f = fixture(); await f.store.refresh();
    f.send.mockImplementationOnce(async () => ({ id: "original" })).mockRejectedValueOnce(new TypeError("GET fallito"));
    expect(await f.store.mutate(path, mutation)).toEqual({ id: "original" });
    expect(f.store.snapshot().pending).toBe(false);
  });
  it("does not execute an older toast as the new latest action", async () => {
    const f = fixture(); await f.store.refresh(); f.setState(state(2, "newer")); await f.store.refresh();
    await expect(f.store.command("undo", "one")).rejects.toThrow("ultima");
    expect(f.calls.every(c => c.path === "/api/history")).toBe(true);
  });
  it("keeps a failed undo available and retries with its original action", async () => {
    const f = fixture(); await f.store.refresh(); f.fail(new TypeError("Rete"));
    await expect(f.store.command("undo", "one")).rejects.toThrow();
    f.setState(state(5, "other")); await f.store.refresh();
    f.fail(null); f.result({ state: state(1), resources: state().undo_action!.resources });
    await f.store.retry();
    const commands = f.calls.filter(c => c.path.endsWith("/undo"));
    expect(commands).toHaveLength(2); expect(commands[1]).toEqual(commands[0]);
    expect(JSON.parse(String(commands[0].options?.body))).toEqual({ action_id: "one", expected_revision: 0 });
    expect(f.store.snapshot().state?.revision).toBe(5);
  });
  it("blocks double clicks synchronously while a write is in flight", async () => {
    const f = fixture(); await f.store.refresh();
    let resolve!: (value: unknown) => void;
    f.send.mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const first = f.store.mutate(path, mutation);
    await expect(f.store.mutate(path, mutation)).rejects.toThrow("corso");
    await expect(f.store.command("undo")).rejects.toThrow("corso");
    resolve({ id: "one" }); await first;
  });
  it("blocks commands for dirty forms, preserves them on remote changes and requires explicit realignment", async () => {
    const f = fixture(); await f.store.refresh(); const reload = vi.fn(async () => undefined);
    f.store.draft("model", true, reload);
    await expect(f.store.command("undo")).rejects.toThrow("compilazione");
    f.setState(state(1)); await f.store.refresh();
    expect(f.store.snapshot().stale).toBe(true); expect(reload).not.toHaveBeenCalled();
    await expect(f.store.mutate(path, mutation)).rejects.toThrow("rileggili");
    await f.store.realign(); expect(reload).toHaveBeenCalledTimes(1);
    expect(f.store.snapshot()).toMatchObject({ dirty: true, stale: false });
    f.store.removeDraft("model"); expect(f.store.snapshot().dirty).toBe(false);
  });
  it("does not treat the user's completed save as a remote conflict", async () => {
    const f = fixture(); await f.store.refresh(); f.store.draft("model", true, async () => undefined);
    f.setState(state(1)); await f.store.mutate(path, mutation);
    expect(f.store.snapshot().stale).toBe(false);
  });
  it("marks a draft stale when another write follows the local commit before its response is read", async () => {
    const f = fixture(); await f.store.refresh(); f.store.draft("model", true, async () => undefined);
    f.setState(state(2)); await f.store.mutate(path, mutation);
    expect(f.store.snapshot().stale).toBe(true);
  });
  it("refreshes resource views after replaying a receipt even if the observed revision is unchanged", async () => {
    const f = fixture(); await f.store.refresh(); f.fail(new TypeError("Rete"));
    await expect(f.store.mutate(path, mutation)).rejects.toThrow();
    const changed = vi.fn(); f.store.onChange(changed); f.fail(null);
    await f.store.mutate(path, mutation);
    expect(changed).toHaveBeenCalledTimes(1);
  });
  it("a remaining draft cannot silently adopt the revision of another local save", async () => {
    const f = fixture(); await f.store.refresh(); f.store.draft("settings", true, async () => undefined);
    f.setState(state(1)); await f.store.mutate(path, mutation);
    await expect(f.store.mutate("/api/accounts/account", { method: "PATCH", body: '{"name":"bozza"}' })).rejects.toThrow("rileggili");
    expect(f.store.snapshot().stale).toBe(true);
    await f.store.realign();
    await f.store.mutate("/api/accounts/account", { method: "PATCH", body: '{"name":"bozza"}' });
  });
  it("realignment failure leaves the draft blocked", async () => {
    const f = fixture(); await f.store.refresh(); f.store.draft("model", true, async () => { throw new Error("Rilettura fallita"); });
    f.setState(state(1)); await f.store.refresh(); await f.store.realign();
    expect(f.store.snapshot()).toMatchObject({ dirty: true, stale: true, error: "Rilettura fallita" });
  });
  it("ignores history reads overtaken by another read or by logout", async () => {
    const f = fixture(); let resolve!: (value: unknown) => void;
    f.send.mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const old = f.store.refresh(); f.setState(state(5)); await f.store.refresh(); resolve(state(1)); await old;
    expect(f.store.snapshot().state?.revision).toBe(5);
    f.send.mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const abandoned = f.store.refresh(); f.store.stop(); resolve(state(9)); await abandoned;
    expect(f.store.snapshot().state?.revision).toBe(5);
  });
  it("never offers a toast for an unrelated newer deletion after a race", async () => {
    const f = fixture(); await f.store.refresh(); f.setState(state(3, "another", "delete"));
    await f.store.mutate(`${path}/row`, { method: "DELETE" });
    expect(f.store.snapshot().toast).toBeNull();
  });
});

describe("history keyboard shortcuts", () => {
  const event = { key: "z", ctrlKey: true, metaKey: false, shiftKey: false, altKey: false, isComposing: false, target: null, defaultPrevented: false };
  it("supports native platform shortcuts", () => {
    expect(historyShortcut(event, false)).toBe("undo");
    expect(historyShortcut({ ...event, shiftKey: true }, false)).toBe("redo");
    expect(historyShortcut({ ...event, key: "y" }, false)).toBe("redo");
    expect(historyShortcut({ ...event, metaKey: true, ctrlKey: false }, false)).toBe("undo");
  });
  it("leaves native field undo, composition and dialogs alone", () => {
    expect(historyShortcut({ ...event, target: { closest: () => ({}) } as never }, false)).toBeNull();
    expect(historyShortcut({ ...event, isComposing: true }, false)).toBeNull();
    expect(historyShortcut({ ...event, defaultPrevented: true }, false)).toBeNull();
    expect(historyShortcut(event, true)).toBeNull();
    expect(historyShortcut({ ...event, key: "y", ctrlKey: false, metaKey: true }, false)).toBeNull();
    expect(historyShortcut({ ...event, key: "y" }, false, "MacIntel")).toBeNull();
  });
});
