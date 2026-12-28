import { describe, expect, it } from "vitest";

import changelog from "../../../CHANGELOG.md?raw";
import { compareVersions, entriesSince, inlineParts, parseChangelog } from "../lib/changelog";

const SAMPLE = `# Registro delle versioni

Regole in testa, da ignorare.

- anche questo punto delle regole

## 0.3.0 — 2026-11-06

Riassunto della versione,
su due righe.

- **Prima novità**: spiegazione
  che continua a capo.
- Seconda novità con \`codice\`.
- **Migrazione 49** (colonna \`users.last_seen_version\`): backup prima.
- **API**: campo nuovo.

## 0.2.1 — 2026-11-05

- Correzione.

## 0.2.0 — 2026-11-04

Solo riassunto.
`;

describe("parseChangelog", () => {
  it("legge versione, data, riassunto e punti, senza le note tecniche", () => {
    const entries = parseChangelog(SAMPLE);
    expect(entries.map((entry) => entry.version)).toEqual(["0.3.0", "0.2.1", "0.2.0"]);
    expect(entries[0]).toEqual({
      version: "0.3.0",
      date: "2026-11-06",
      summary: "Riassunto della versione, su due righe.",
      bullets: ["**Prima novità**: spiegazione che continua a capo.", "Seconda novità con `codice`."]
    });
    expect(entries[1]).toMatchObject({ summary: "", bullets: ["Correzione."] });
    expect(entries[2]).toMatchObject({ summary: "Solo riassunto.", bullets: [] });
  });

  it("legge il CHANGELOG vero, e la versione del bundle ci ha la sua voce", () => {
    const entries = parseChangelog(changelog);
    // Anche il primo rilascio pubblico ha un registro valido con una sola voce.
    const headings = [...changelog.matchAll(/^## (\d+\.\d+\.\d+)\b/gm)].map((match) => match[1]);
    expect(entries.map((entry) => entry.version)).toEqual(headings);
    expect(entries[0]?.version).toBe(__APP_VERSION__);
    const current = entries.find((entry) => entry.version === __APP_VERSION__);
    expect(current, `manca la voce ${__APP_VERSION__} nel CHANGELOG`).toBeDefined();
    expect(current!.bullets.length + current!.summary.length).toBeGreaterThan(0);
    for (const entry of entries) {
      expect(entry.bullets.some((text) => /^\*\*Migrazione/.test(text))).toBe(false);
    }
  });
});

describe("versioni", () => {
  it("confronta numero per numero, non come testo", () => {
    expect(compareVersions("0.10.0", "0.9.9")).toBeGreaterThan(0);
    expect(compareVersions("0.39.0", "0.39.0")).toBe(0);
    expect(compareVersions("1.0.0", "0.99.99")).toBeGreaterThan(0);
    expect(compareVersions("rotta", "0.0.1")).toBeLessThan(0);
  });

  it("prende le versioni dopo quella vista fino a quella in uso, dalla più nuova", () => {
    const entries = parseChangelog(SAMPLE);
    expect(entriesSince(entries, "0.2.0", "0.3.0").map((entry) => entry.version)).toEqual(["0.3.0", "0.2.1"]);
    expect(entriesSince(entries, "0.3.0", "0.3.0")).toEqual([]);
    // Una scheda rimasta alla build vecchia non annuncia versioni future.
    expect(entriesSince(entries, "0.2.0", "0.2.1").map((entry) => entry.version)).toEqual(["0.2.1"]);
  });
});

describe("inlineParts", () => {
  it("riconosce grassetto, codice e link", () => {
    expect(inlineParts("**Nuovo**: vedi `x` e [la guida](docs/a.md).")).toEqual([
      { kind: "strong", text: "Nuovo" },
      { kind: "text", text: ": vedi " },
      { kind: "code", text: "x" },
      { kind: "text", text: " e " },
      { kind: "text", text: "la guida" },
      { kind: "text", text: "." }
    ]);
  });
});
