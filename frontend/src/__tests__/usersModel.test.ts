import { describe, expect, it } from "vitest";

import { formatSize, formatWhen, parseUsersTab } from "../routes/users/model";
import { passwordStrength } from "../components/AuthCard";

describe("Utenti e profili", () => {
  it("dice quando in parole, rispetto a oggi", () => {
    const now = new Date(2026, 10, 3, 9, 0);
    expect(formatWhen(new Date(2026, 10, 3, 8, 15).toISOString(), now)).toBe("oggi alle 08:15");
    expect(formatWhen(new Date(2026, 10, 2, 18, 30).toISOString(), now)).toBe("ieri alle 18:30");
    expect(formatWhen(new Date(2026, 9, 27, 22, 5).toISOString(), now)).toBe("27/10/2026 alle 22:05");
    expect(formatWhen(null, now)).toBe("mai");
  });

  it("scrive le dimensioni dei file", () => {
    expect(formatSize(48.6 * 1024 * 1024)).toBe("48,6 MB");
    expect(formatSize(2.5 * 1024 ** 3)).toBe("2,5 GB");
    expect(formatSize(820 * 1024)).toBe("820 kB");
    expect(formatSize(null)).toBe("n.d.");
  });

  it("riconosce la linguetta, se no parte dagli utenti", () => {
    expect(parseUsersTab("backup")).toBe("backup");
    expect(parseUsersTab("altro")).toBe("utenti");
    expect(parseUsersTab(null)).toBe("utenti");
  });

  it("giudica la password mentre si scrive", () => {
    expect(passwordStrength("")).toBe(0);
    expect(passwordStrength("corta")).toBe(1);
    expect(passwordStrength("password")).toBe(2);
    expect(passwordStrength("Password12")).toBe(3);
    expect(passwordStrength("Nuova-password-2026")).toBe(4);
  });
});
