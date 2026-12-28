/** Local diagnostics: no messages, payloads, user values or full URLs. */
type EventKind = "render" | "exception" | "rejection" | "network" | "response" | "handled" | "warning" | "http";
interface ClientEvent {
  event: EventKind; route: string; error_type: string; count: number;
  source?: string; line?: number; column?: number; reference?: string; http_status?: number;
}
let user: string | null = null;
let queue: ClientEvent[] = [];
let generation = 0;
let sending = false;
let installed = false;
const seen = new Map<string, number>();
let errors = new WeakSet<object>();
const routeParts = new Set("api portfolios real model instruments new analysis factor-models wealth accounts brokers watchlists comparisons diagnostics admin settings history imports import-rows import-documents cards prices refresh transactions factors auth login logout guide overview performance composition holdings snapshots select portfolio-groups cashflow movements construction tax wallets scenarios regression rebalance entry-plan asset-allocation coverage metadata quote users refresh-all factor-analysis factor-data sources revisions runs policy automation runtime-tests validation preview commit details".split(" "));
function diagnosticRoute(path = window.location.pathname): string {
  return path.split("?")[0].split("/").map(part => !part || routeParts.has(part) ? part : ":id").join("/").slice(0, 80);
}
export function setDiagnosticUser(id: string | null) {
  if (user !== id) { generation++; queue = []; seen.clear(); errors = new WeakSet<object>(); user = id; }
  if (id) void flushDiagnostics();
}
/** A failed response the app never produced (proxy error, server down): the server has no record of it. */
export function reportHttpFailure(status: number, route: string) {
  if (Number.isInteger(status) && status >= 100 && status <= 599) reportClientEvent("http", undefined, route, undefined, 1, status);
}
export function reportClientEvent(event: EventKind, error?: unknown, route?: string, reference?: string, count = 1, httpStatus?: number) {
  if (!user || (error instanceof DOMException && error.name === "AbortError")) return;
  // API failures already have a server record and are linked by the HTTP client.
  if (error && typeof error === "object") {
    if (("name" in error && error.name === "ApiError") || errors.has(error)) return;
    errors.add(error);
  }
  const type = error instanceof Error ? error.name : "Unknown";
  const item: ClientEvent = { event, route: diagnosticRoute(route), error_type: ["Error", "TypeError", "RangeError", "ReferenceError", "SyntaxError"].includes(type) ? type : "Unknown", count: Math.min(10000, Math.max(1, count)) };
  if (reference && /^[A-Za-z0-9_-]{1,80}$/.test(reference)) item.reference = reference;
  if (httpStatus !== undefined) item.http_status = httpStatus;
  if (error instanceof Error && error.stack) {
    for (const match of error.stack.matchAll(/(https?:\/\/[^\s)]+):(\d+):(\d+)/g)) {
      try {
        const url = new URL(match[1]);
        const source = url.pathname.split("/").pop() || "";
        if (url.origin === window.location.origin && url.pathname.startsWith("/assets/") && /^[A-Za-z0-9_.-]+\.js$/.test(source)) {
          item.source = source; item.line = Number(match[2]); item.column = Number(match[3]); break;
        }
      } catch { /* discard untrusted stack data */ }
    }
  }
  const key = JSON.stringify({ ...item, reference: undefined });
  const now = Date.now();
  if (now - (seen.get(key) ?? 0) < 60000) return;
  seen.set(key, now);
  if (seen.size > 200) seen.delete(seen.keys().next().value!);
  queue.push(item); queue = queue.slice(-50);
  void flushDiagnostics();
}
export async function flushDiagnostics() {
  if (!user || sending || !queue.length || !navigator.onLine) return;
  sending = true;
  const owner = generation;
  const batch = queue.slice(0, 20);
  try {
    const response = await fetch(`${window.INVESTMENT_API_BASE_URL ?? ""}/api/diagnostics/client-events`, {
      method: "POST", credentials: "include", headers: { "Content-Type": "application/json", "X-Expected-User": user },
      body: JSON.stringify({ events: batch })
    });
    if (owner !== generation) return;
    if (response.ok) queue = queue.filter(item => !batch.includes(item));
    else if ([401, 403, 409].includes(response.status)) setDiagnosticUser(null);
    else if (response.status === 422) queue = queue.filter(item => !batch.includes(item));
  } catch { /* Retain bounded queue; never report telemetry failures. */ }
  finally { sending = false; }
}
export function installDiagnostics() {
  if (installed) return;
  installed = true;
  window.addEventListener("error", e => reportClientEvent("exception", e.error));
  window.addEventListener("unhandledrejection", e => reportClientEvent("rejection", e.reason));
  window.addEventListener("online", () => void flushDiagnostics());
  window.addEventListener("auth:changed", () => setDiagnosticUser(null));
  window.setInterval(() => void flushDiagnostics(), 15000);
}
