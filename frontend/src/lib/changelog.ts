/**
 * Le novità di ogni versione, lette dal CHANGELOG.md del repository al momento
 * della build. Ogni voce ha la forma
 *
 *   ## 0.40.0 — 2026-11-06
 *
 *   Una riga di riassunto.
 *
 *   - **Cosa cambia**: spiegazione, anche su più righe.
 *
 * Le note per l'aggiornamento (un punto che inizia con "**Migrazione" o
 * "**API") servono a chi installa, non a chi usa l'app: il dialogo le salta.
 */

export interface ChangelogEntry {
  version: string;
  date: string | null;
  summary: string;
  bullets: string[];
}

const HEADING = /^##\s+(\d+\.\d+\.\d+)\s*(?:[—–-]\s*(\d{4}-\d{2}-\d{2}))?\s*$/;
const TECHNICAL = /^\*\*(Migrazione|API)\b|^API:/;

export function parseChangelog(raw: string): ChangelogEntry[] {
  const entries: ChangelogEntry[] = [];
  let current: (ChangelogEntry & { summaryLines: string[] }) | null = null;
  let bullet: string[] | null = null;
  const closeBullet = () => {
    if (current && bullet) current.bullets.push(bullet.join(" "));
    bullet = null;
  };
  const closeEntry = () => {
    closeBullet();
    if (current) {
      const { summaryLines, ...entry } = current;
      entries.push({ ...entry, summary: summaryLines.join(" ") });
    }
  };
  for (const line of raw.split(/\r?\n/)) {
    const heading = HEADING.exec(line);
    if (heading) {
      closeEntry();
      current = { version: heading[1], date: heading[2] ?? null, summary: "", bullets: [], summaryLines: [] };
      continue;
    }
    if (!current) continue;
    if (/^#/.test(line)) { closeEntry(); current = null; continue; }
    const item = /^[-*]\s+(.*)$/.exec(line);
    if (item) { closeBullet(); bullet = [item[1].trim()]; continue; }
    const text = line.trim();
    if (!text) continue;
    if (bullet) bullet.push(text);
    else if (!current.bullets.length) current.summaryLines.push(text);
  }
  closeEntry();
  return entries.map((entry) => ({ ...entry, bullets: entry.bullets.filter((text) => !TECHNICAL.test(text)) }));
}

/** Confronto fra versioni MAGGIORE.MINORE.CORREZIONE; una versione illeggibile vale 0.0.0. */
export function compareVersions(a: string, b: string): number {
  const parts = (value: string) => {
    const match = /^(\d+)\.(\d+)\.(\d+)/.exec(value.trim());
    return match ? match.slice(1).map(Number) : [0, 0, 0];
  };
  const left = parts(a);
  const right = parts(b);
  for (let index = 0; index < 3; index += 1) {
    if (left[index] !== right[index]) return left[index] - right[index];
  }
  return 0;
}

/** Le versioni uscite dopo `seen`, fino a `current` compresa, dalla più recente. */
export function entriesSince(entries: ChangelogEntry[], seen: string, current: string): ChangelogEntry[] {
  return entries
    .filter((entry) => compareVersions(entry.version, seen) > 0 && compareVersions(entry.version, current) <= 0)
    .sort((a, b) => compareVersions(b.version, a.version));
}

type InlinePart = { kind: "text" | "strong" | "code"; text: string };

/** Il poco markdown dei punti: **grassetto**, `codice` e [testo](link) ridotto al testo. */
export function inlineParts(text: string): InlinePart[] {
  const parts: InlinePart[] = [];
  const pattern = /\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\([^)]*\)/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    const index = match.index ?? 0;
    if (index > last) parts.push({ kind: "text", text: text.slice(last, index) });
    if (match[1] !== undefined) parts.push({ kind: "strong", text: match[1] });
    else if (match[2] !== undefined) parts.push({ kind: "code", text: match[2] });
    else parts.push({ kind: "text", text: match[3] });
    last = index + match[0].length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}
