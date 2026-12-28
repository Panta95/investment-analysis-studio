import { describe, expect, it } from "vitest";

import { MAX_TRAIL, type Origin, nextTrail, pageLabel } from "../navigation/returnTrail";

const at = (path: string, label = path): Origin => ({ path, pathname: path.split("?")[0], label, scrollY: 0 });
const portfolio = at("/portfolios/real/p1?tab=transactions", "Fineco · Movimenti");

describe("nextTrail", () => {
  it("ricorda la pagina lasciata, linguetta compresa", () => {
    expect(nextTrail([], portfolio, "/instruments/c1", "other")).toEqual([portfolio]);
  });

  it("cambiare linguetta nella stessa pagina non crea origini", () => {
    expect(nextTrail([portfolio], at("/instruments/c1?view=tax"), "/instruments/c1", "other")).toEqual([portfolio]);
  });

  it("tornando all'origine, con il pulsante o per altra strada, la consuma", () => {
    const card = at("/instruments/c1?view=tax");
    expect(nextTrail([portfolio], card, "/portfolios/real/p1", "return")).toEqual([]);
    expect(nextTrail([portfolio], card, "/portfolios/real/p1", "other")).toEqual([]);
  });

  it("si accumula su più salti e torna indietro un passo alla volta", () => {
    const card = at("/instruments/c1");
    const trail = nextTrail([portfolio], card, "/tax", "other");
    expect(trail).toEqual([portfolio, card]);
    expect(nextTrail(trail, at("/tax"), "/instruments/c1", "return")).toEqual([portfolio]);
  });

  it("un reindirizzamento non lascia un'origine, ma la consuma se ci torna", () => {
    expect(nextTrail([], at("/"), "/wealth", "replace")).toEqual([]);
    expect(nextTrail([portfolio], at("/instruments/c1"), "/portfolios/real/p1", "replace")).toEqual([]);
  });

  it("la navigazione principale riparte da capo", () => {
    expect(nextTrail([portfolio], at("/instruments/c1"), "/analysis", "fresh")).toEqual([]);
  });

  it("non tiene doppioni né più di cinque passi", () => {
    let trail: Origin[] = [];
    for (let index = 0; index < 8; index += 1) trail = nextTrail(trail, at(`/accounts/a${index}`), `/accounts/a${index + 1}`, "other");
    expect(trail).toHaveLength(MAX_TRAIL);
    expect(trail[trail.length - 1].pathname).toBe("/accounts/a7");
    const again = nextTrail([portfolio, at("/instruments/c1")], at("/portfolios/real/p1?tab=positions"), "/tax", "other");
    expect(again.map((item) => item.path)).toEqual(["/instruments/c1", "/portfolios/real/p1?tab=positions"]);
  });
});

describe("pageLabel", () => {
  it("titolo e linguetta, altrimenti il nome della sezione", () => {
    expect(pageLabel("Fineco", "Movimenti", "/portfolios/real/p1")).toBe("Fineco · Movimenti");
    expect(pageLabel(null, null, "/instruments/c1")).toBe("Strumenti");
    expect(pageLabel("Fiscalità", "Fiscalità", "/tax")).toBe("Fiscalità");
    expect(pageLabel(undefined, undefined, "/sconosciuta")).toBe("pagina precedente");
  });
});
