import { afterEach, describe, expect, it, vi } from "vitest";
import { constructionFingerprint, duplicateAllocation, implementAllocation, latestMappings } from "../lib/construction";
import { allocationTotal } from "../routes/construction/model";
import type { Allocation, CmaMapping } from "../types/construction";

afterEach(() => vi.unstubAllGlobals());

describe("laboratorio CMA", () => {
  it("riconosce gli stessi input anche dopo il riordino dei campi nel database", () => {
    expect(constructionFingerprint({ capital: 10000, a: [{ y: 2, x: 1 }] })).toBe(constructionFingerprint({ a: [{ x: 1, y: 2 }], capital: 10000 }));
    expect(constructionFingerprint({ capital: 10000 })).not.toBe(constructionFingerprint({ capital: 20000 }));
    expect(constructionFingerprint({ a: [{ x: 1, mapping_id: null }] })).toBe(constructionFingerprint({ a: [{ x: 1 }] }));
  });
  const allocation: Allocation = { id: "a", name: "Allocazione", kind: "assets", positions: [{ asset_id: "equity", weight_pct: 60, implementation_card_id: "one" }, { asset_id: "bonds", weight_pct: 40, implementation_card_id: "two" }] };
  it("crea varianti anche quando randomUUID non è disponibile", () => {
    vi.stubGlobal("crypto", { getRandomValues: crypto.getRandomValues.bind(crypto) });
    const duplicate = duplicateAllocation(allocation);
    const implemented = implementAllocation(allocation, []);
    expect(duplicate.id).toMatch(/^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/);
    expect(implemented.id).not.toBe(duplicate.id);
  });
  it("duplica senza condividere i pesi con l’originale", () => {
    const duplicate = duplicateAllocation(allocation);
    duplicate.positions[0].weight_pct = 80;
    expect(allocation.positions[0].weight_pct).toBe(60);
    expect(duplicate.id).not.toBe(allocation.id);
    expect(allocationTotal(allocation)).toBe(100);
  });
  it("conserva i pesi passando dagli asset agli strumenti e richiede copertura completa", () => {
    const converted = implementAllocation(allocation, []);
    expect(converted.kind).toBe("instruments");
    expect(converted.positions.map(p => p.weight_pct)).toEqual([60, 40]);
    expect(converted.positions[0].asset_id).toBeUndefined();
    expect(() => implementAllocation({ ...allocation, positions: [{ asset_id: "equity", weight_pct: 100 }] }, [])).toThrow("Scegli uno strumento");
  });
  it("unisce lo stesso strumento e seleziona l’ultima versione senza alterare vecchi riferimenti", () => {
    const mappings = [{ id: "old", card_id: "one", revision: 1 }, { id: "latest", card_id: "one", revision: 2 }] as CmaMapping[];
    expect(latestMappings(mappings).map(m => m.id)).toEqual(["latest"]);
    const converted = implementAllocation({ ...allocation, positions: allocation.positions.map(p => ({ ...p, implementation_card_id: "one" })) }, mappings);
    expect(converted.positions).toEqual([{ card_id: "one", weight_pct: 100, mapping_id: "latest" }]);
    expect(mappings[0].id).toBe("old");
  });
});
