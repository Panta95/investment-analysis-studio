import { reportClientEvent, reportHttpFailure } from "../lib/telemetry";
import { mutationBridge, mutationScope, requestGeneration } from "../history/bridge";
export const API_BASE_URL = window.INVESTMENT_API_BASE_URL ?? "";

declare global {
  interface Window {
    INVESTMENT_API_BASE_URL?: string;
  }
}

// Evento globale emesso quando il backend risponde 401 fuori dalle route di
// autenticazione: AuthContext lo intercetta e riporta l'utente al login.
export const UNAUTHORIZED_EVENT = "auth:unauthorized";
export const AUTH_CHANGED_EVENT = "auth:changed";

export const DIAGNOSTIC_ERROR_EVENT = "diagnostics:error";
export function reportDiagnosticError(reference: string | null) {
  if (reference) window.dispatchEvent(new CustomEvent(DIAGNOSTIC_ERROR_EVENT, { detail: reference }));
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail?: unknown,
    readonly requestId?: string | null
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const owner = requestGeneration();
  const coordinator = mutationBridge();
  const result = coordinator && mutationScope(path, options.method)
    ? await coordinator.mutate<T>(path, options)
    : await rawRequest<T>(path, options);
  if (!path.startsWith("/api/auth/") && owner !== requestGeneration()) throw new DOMException("", "AbortError");
  return result;
}

const usesTelemetry = (path: string) => !path.startsWith("/api/admin/diagnostics") && !path.startsWith("/api/diagnostics/") && !path.startsWith("/api/auth/");

/** Shared authenticated transport; the caller chooses JSON or streaming. */
export async function requestResponse(path: string, options: RequestInit = {}) {
  const owner = requestGeneration();
  const userId = mutationBridge()?.userId;
  const telemetry = usesTelemetry(path);
  const assertCurrent = () => {
    if (!path.startsWith("/api/auth/") && owner !== requestGeneration()) throw new DOMException("", "AbortError");
  };
  const response = await fetch(`${API_BASE_URL}${path}`, {
    credentials: "include",
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...Object.fromEntries(new Headers(options.headers).entries()),
      ...(!path.startsWith("/api/auth/") && userId ? { "X-Expected-User": userId } : {})
    }
  }).catch(error => { if (telemetry) reportClientEvent("network", error, path); throw error; });

  try { assertCurrent(); } catch (error) {
    await response.body?.cancel().catch(() => {});
    throw error;
  }
  const responseUser = response.headers.get("X-Authenticated-User");
  if (!path.startsWith("/api/auth/") && userId && responseUser && responseUser !== userId) {
    await response.body?.cancel().catch(() => {});
    window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
    throw new DOMException("", "AbortError");
  }
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/api/auth/")) {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    let message = "Richiesta non riuscita.";
    let detail: unknown;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      detail = payload.detail;
      if (typeof detail === "string") {
        message = detail;
      } else if (
        detail &&
        typeof detail === "object" &&
        "message" in detail &&
        typeof detail.message === "string"
      ) {
        message = detail.message;
      }
    } catch {
      message = response.statusText || message;
    }
    assertCurrent();
    if (detail && typeof detail === "object" && "code" in detail && detail.code === "session_changed") {
      window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
    }
    const reference = response.headers.get("X-Request-ID");
    // Without X-Request-ID the response did not come from the app (proxy, server down).
    if (!reference && telemetry) reportHttpFailure(response.status, path);
    if (!path.startsWith("/api/admin/diagnostics") && !path.startsWith("/api/auth/")) reportDiagnosticError(reference);
    throw new ApiError(message, response.status, detail, reference);
  }

  return { response, assertCurrent };
}

export async function rawRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const { response, assertCurrent } = await requestResponse(path, options);
  const telemetry = usesTelemetry(path);

  if (response.status === 204) {
    return undefined as T;
  }

  try {
    const data = await response.json() as T;
    assertCurrent();
    return data;
  } catch (error) {
    if (telemetry) reportClientEvent("response", error, path, response.headers.get("X-Request-ID") ?? undefined);
    throw error;
  }
}
