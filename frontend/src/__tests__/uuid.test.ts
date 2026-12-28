import { afterEach, describe, expect, it, vi } from "vitest";
import { newUuid } from "../lib/uuid";

afterEach(() => vi.unstubAllGlobals());

describe("UUID senza crypto.randomUUID", () => {
  it("produce un UUID v4 valido anche agli estremi dei byte casuali", () => {
    for (const [byte, expected] of [
      [0, "00000000-0000-4000-8000-000000000000"],
      [255, "ffffffff-ffff-4fff-bfff-ffffffffffff"],
    ] as const) {
      vi.stubGlobal("crypto", { getRandomValues: (bytes: Uint8Array) => bytes.fill(byte) });
      expect(newUuid()).toBe(expected);
    }
  });

  it("genera identificativi distinti usando getRandomValues senza randomUUID", () => {
    const getRandomValues = crypto.getRandomValues.bind(crypto);
    vi.stubGlobal("crypto", { getRandomValues });
    const ids = Array.from({ length: 100 }, () => newUuid());
    expect(new Set(ids).size).toBe(ids.length);
    for (const id of ids) expect(id).toMatch(/^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/);
  });
});
