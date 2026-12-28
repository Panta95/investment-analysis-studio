import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

let auth: typeof import("../api/auth");
let instruments: typeof import("../api/instruments");
let accounts: typeof import("../api/accounts");
let portfolios: typeof import("../api/portfolios");
let wealth: typeof import("../api/wealth");
let prices: typeof import("../api/prices");
let http: typeof import("../api/http");
const browser = Object.assign(new EventTarget(), {
  INVESTMENT_API_BASE_URL: "https://api.example.test"
});
const fetchMock = vi.fn<typeof fetch>();

beforeAll(async () => {
  vi.stubGlobal("window", browser);
  vi.stubGlobal("fetch", fetchMock);
  auth = await import("../api/auth");
  instruments = await import("../api/instruments");
  accounts = await import("../api/accounts");
  portfolios = await import("../api/portfolios");
  wealth = await import("../api/wealth");
  prices = await import("../api/prices");
  http = await import("../api/http");
});
beforeEach(() => fetchMock.mockReset());
afterAll(() => vi.unstubAllGlobals());

describe("Domain APIs and authenticated transport", () => {
  it("sends JSON and session cookies to the configured base URL", async () => {
    fetchMock.mockResolvedValue(Response.json({ authenticated: true }));
    const payload = { username: "test", password: "test-password" };
    await auth.login(payload);
    expect(fetchMock).toHaveBeenCalledWith("https://api.example.test/api/auth/login", {
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      method: "POST",
      body: JSON.stringify(payload)
    });
  });

  it("preserves structured conflict details and instanceof checks", async () => {
    const detail = { code: "listing_identifier_conflict", message: "Scheda già presente", existing_cards: [] };
    fetchMock.mockResolvedValue(Response.json({ detail }, { status: 409 }));
    const error = await instruments.getInstrumentCard("card").catch(error => error);
    expect(error).toBeInstanceOf(http.ApiError);
    expect(error).toMatchObject({ status: 409, message: detail.message, detail });
  });

  it("emits unauthorized once for a protected route, but not for a failed login", async () => {
    const unauthorized = vi.fn();
    browser.addEventListener(http.UNAUTHORIZED_EVENT, unauthorized);
    try {
      fetchMock.mockImplementation(async () => Response.json({ detail: "Non autorizzato" }, { status: 401 }));
      await expect(accounts.listAccounts()).rejects.toMatchObject({ status: 401 });
      await expect(auth.login({ username: "test", password: "wrong" })).rejects.toMatchObject({ status: 401 });
      expect(unauthorized).toHaveBeenCalledTimes(1);
    } finally {
      browser.removeEventListener(http.UNAUTHORIZED_EVENT, unauthorized);
    }
  });

  it("rejects responses for a replaced user and requests an authoritative session refresh", async () => {
    const { installMutationBridge } = await import("../history/bridge");
    const uninstall = installMutationBridge({ userId: "original", mutate: async () => { throw new Error("unused"); } });
    const changed = vi.fn(); browser.addEventListener(http.AUTH_CHANGED_EVENT, changed);
    try {
      fetchMock.mockResolvedValue(Response.json({ results: ["foreign"] }, { headers: { "X-Authenticated-User": "other" } }));
      await expect(accounts.listAccounts()).rejects.toMatchObject({ name: "AbortError" });
      expect(fetchMock.mock.calls[0][1]?.headers).toMatchObject({ "X-Expected-User": "original" });
      expect(changed).toHaveBeenCalledTimes(1);
      fetchMock.mockResolvedValue(Response.json({ detail: { code: "session_changed", message: "Sessione cambiata" } }, { status: 409 }));
      await expect(accounts.listAccounts()).rejects.toMatchObject({ status: 409 });
      expect(changed).toHaveBeenCalledTimes(2);
    } finally { uninstall(); browser.removeEventListener(http.AUTH_CHANGED_EVENT, changed); }
  });

  it("an old 401 cannot log out the user who signed in after the request", async () => {
    const { installMutationBridge } = await import("../history/bridge");
    let resolve!: (value: Response) => void;
    const endOld = installMutationBridge({ userId: "old", mutate: async () => { throw new Error("unused"); } });
    fetchMock.mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const unauthorized = vi.fn(); browser.addEventListener(http.UNAUTHORIZED_EVENT, unauthorized);
    const old = accounts.listAccounts();
    endOld();
    const endNew = installMutationBridge({ userId: "new", mutate: async () => { throw new Error("unused"); } });
    try {
      resolve(Response.json({ detail: "Sessione scaduta" }, { status: 401 }));
      await expect(old).rejects.toMatchObject({ name: "AbortError" });
      expect(unauthorized).not.toHaveBeenCalled();
    } finally { endNew(); browser.removeEventListener(http.UNAUTHORIZED_EVENT, unauthorized); }
  });

  it("handles empty responses and encodes identifiers", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await expect(accounts.deleteAccount("account / A")).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0][0]).toBe("https://api.example.test/api/accounts/account%20%2F%20A");
  });

  it("keeps aggregate and portfolio history queries consistent", async () => {
    fetchMock.mockImplementation(async () => Response.json({}));
    const benchmark = { kind: "card" as const, id: "ETF / A" };
    await portfolios.getPortfolioHistory("p", "2024-01-01", benchmark);
    await wealth.getWealthHistory("2024-01-01", benchmark);
    await wealth.getGroupHistory("g", "2024-01-01", benchmark);
    await wealth.getAccountHistory("a", "2024-01-01", benchmark);
    for (const [url] of fetchMock.mock.calls) {
      const params = new URL(String(url)).searchParams;
      expect(params.get("start")).toBe("2024-01-01");
      expect(params.get("benchmark_card_id")).toBe("ETF / A");
      expect(params.has("benchmark_portfolio_id")).toBe(false);
    }
  });

  it("passes the cash scope explicitly for every aggregate overview and history", async () => {
    fetchMock.mockImplementation(async () => Response.json({}));
    for (const includeAccounts of [false, true]) {
      fetchMock.mockClear();
      await wealth.getWealthOverview(includeAccounts);
      await wealth.getGroupOverview("g", includeAccounts);
      await wealth.getAccountOverview("a", includeAccounts);
      await wealth.getWealthHistory(undefined, null, includeAccounts);
      await wealth.getGroupHistory("g", undefined, null, includeAccounts);
      await wealth.getAccountHistory("a", undefined, null, includeAccounts);
      expect(fetchMock).toHaveBeenCalledTimes(6);
      for (const [url] of fetchMock.mock.calls) {
        expect(new URL(String(url)).searchParams.get("include_accounts")).toBe(String(includeAccounts));
      }
    }
  });

  it("forwards cancellation and preserves non-JSON error messages", async () => {
    const controller = new AbortController();
    fetchMock.mockImplementation(async (_url, options) => {
      expect(options?.signal).toBe(controller.signal);
      throw new DOMException("Aborted", "AbortError");
    });
    await expect(prices.refreshFxRates(["USD"], controller.signal)).rejects.toMatchObject({ name: "AbortError" });
    fetchMock.mockResolvedValue(new Response("unavailable", { status: 503, statusText: "Service Unavailable" }));
    await expect(accounts.listAccounts()).rejects.toMatchObject({ status: 503, message: "Service Unavailable" });
  });
});

describe("broker imports and history coordination", () => {
  it("coordinates commit retries while keeping previews and uploads out of financial history", async () => {
    const { mutationScope, installMutationBridge } = await import("../history/bridge");
    const { commitImport, getImport, deleteImportDocument } = await import("../api/brokerImports");
    expect(mutationScope("/api/imports/batch/commit", "POST")).toBe("supported");
    expect(mutationScope("/api/portfolios/p/imports", "POST")).toBeNull();
    const mutate = vi.fn().mockResolvedValue({ inserted: 1, updated: 0 });
    const remove = installMutationBridge({ userId: "tester", mutate });
    try {
      const preview = { id: "batch", preview_token: "token" } as Parameters<typeof commitImport>[0];
      const rows = [{ id: "row", version: 2 }] as Parameters<typeof commitImport>[1];
      await commitImport(preview, rows);
      expect(mutate).toHaveBeenCalledWith("/api/imports/batch/commit", expect.objectContaining({ method: "POST", body: JSON.stringify({ preview_token: "token", rows: [{ id: "row", version: 2 }] }) }));
      fetchMock.mockImplementation(async () => Response.json({ id: "batch" }));
      await getImport("batch");
      await deleteImportDocument("doc");
      expect(mutate).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls.at(-1)?.[1]?.headers).toMatchObject({ "X-Expected-User": "tester" });
    } finally { remove(); }
  });
});
