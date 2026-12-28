import { describe, expect, it } from "vitest";

import { panelStorageKey, scrollStorageKey } from "../lib/panels";

// Le preferenze dei riquadri (aperto o chiuso, altezza di un elenco) restano nel
// browser: due persone che lo usano a turno non devono passarsele. Era un
// collaudo E2E sull'elenco dei portafogli, che dal giro 9 non ha più riquadri.
describe("chiavi delle preferenze dei riquadri", () => {
  it("separano gli utenti sulla stessa pagina", () => {
    expect(panelStorageKey("a", "/portfolios", "elenco")).not.toBe(panelStorageKey("b", "/portfolios", "elenco"));
    expect(scrollStorageKey("a", "/x", "/registro", undefined, "Elenco")).not.toBe(scrollStorageKey("b", "/x", "/registro", undefined, "Elenco"));
  });

  it("separano le pagine e i riquadri dello stesso utente", () => {
    expect(panelStorageKey("a", "/x", "uno")).not.toBe(panelStorageKey("a", "/y", "uno"));
    expect(scrollStorageKey("a", "/x", "/p", "1", "Elenco")).not.toBe(scrollStorageKey("a", "/x", "/p", "2", "Elenco"));
  });

  it("senza utente usano una chiave anonima, non quella di un altro", () => {
    expect(panelStorageKey(null, "/x", "uno")).toBe("panel:anonymous:/x:uno");
  });
});
