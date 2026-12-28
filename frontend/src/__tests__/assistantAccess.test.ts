import { describe, expect, it } from "vitest";

import { canUseAssistant, effectiveAccess, openUntilLabel } from "../lib/assistantAccess";
import type { AuthUser } from "../types/auth";

describe("accesso per l'assistente", () => {
  const now = new Date(2026, 10, 25, 14, 48);

  it("dice fino a quando resta aperto", () => {
    expect(openUntilLabel(new Date(2026, 10, 25, 18, 48).toISOString(), now)).toBe("fino alle 18:48");
    expect(openUntilLabel(new Date(2026, 10, 26, 0, 0).toISOString(), now)).toBe("fino a mezzanotte");
    expect(openUntilLabel(new Date(2026, 11, 2, 16, 48).toISOString(), now)).toBe("fino al 02/12 alle 16:48");
  });

  it("un'apertura a tempo scaduta vale come pausa", () => {
    expect(effectiveAccess(null, now)).toBe("paused");
    expect(effectiveAccess({ state: "timed", open_until: new Date(2026, 10, 25, 14, 0).toISOString() }, now)).toBe("paused");
    expect(effectiveAccess({ state: "timed", open_until: new Date(2026, 10, 25, 15, 0).toISOString() }, now)).toBe("timed");
    expect(effectiveAccess({ state: "open", open_until: null }, now)).toBe("open");
  });

  it("l'amministratore sempre, gli altri se abilitati", () => {
    const user = { role: "member", api_tokens_enabled: false } as AuthUser;
    expect(canUseAssistant(null)).toBe(false);
    expect(canUseAssistant(user)).toBe(false);
    expect(canUseAssistant({ ...user, api_tokens_enabled: true })).toBe(true);
    expect(canUseAssistant({ ...user, role: "admin" })).toBe(true);
  });
});
