/** Linguetta Fisco delle cripto (giro C7): etichette e collegamenti condivisi. */

import { formatCurrency, formatPercent } from "../../lib/format";
import type { TaxAssetRow, TaxWarning, TaxYear } from "../../types/crypto";
import { formatQuantity } from "./format";
import { KIND_INFO, SUBTYPE_LABELS, dayAndTime, sourceLabel } from "./operations";

/** Il registro filtrato sull'operazione, con il dettaglio già aperto. */
export function registryLink(item: { operation_id: string | null; source_ref?: string | null }): string | null {
  if (!item.operation_id) return null;
  const params = new URLSearchParams({ q: item.source_ref || item.operation_id, open: item.operation_id });
  return `/crypto/operations?${params.toString()}`;
}

/** «Scambio», «Provento · airdrop»: il tipo di un'operazione in due parole. */
export function kindLabel(kind: string | null | undefined, subtype?: string | null): string {
  const label = kind && kind in KIND_INFO ? KIND_INFO[kind as keyof typeof KIND_INFO].label : kind ?? "Operazione";
  return subtype ? `${label} · ${SUBTYPE_LABELS[subtype] ?? subtype}` : label;
}

/** «Binance-Transaction-History#366» o «Excel Swap#113»: l'origine senza il nome ripetuto. */
export function originText(source: string | null | undefined, ref: string | null | undefined): string {
  const label = sourceLabel(source ?? "manual");
  if (!ref) return label;
  return ref.toLowerCase().startsWith(label.toLowerCase()) ? ref : `${label} ${ref}`;
}

export const day = (iso: string | null | undefined): string => (iso ? dayAndTime(iso).day : "");

/** Un anno è dichiarato quando ha i numeri congelati (dall'Excel o dalla chiusura). */
export function isDeclared(year: TaxYear): boolean {
  return year.declared?.status === "closed";
}

export function declaredIncome(year: TaxYear): number | null {
  const value = year.declared?.income_eur;
  if (value == null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** Plusvalenze nette più proventi: ciò che si confronta con la franchigia. */
export function thresholdBase(year: TaxYear): number {
  return year.net_eur + year.income_eur;
}

export function rateLabel(year: TaxYear): string {
  const rate = formatPercent(year.rate * 100, 0);
  return year.reduced_rate ? `${rate} · ${formatPercent(year.reduced_rate * 100, 0)} token in euro` : rate;
}

/** Strati contro registro: lo stato in due parole e il perché sotto. */
export function matchInfo(row: TaxAssetRow): { ok: boolean; label: string; detail: string | null } {
  switch (row.match) {
    case "ok":
      return { ok: true, label: "torna", detail: null };
    case "short":
      return {
        ok: false,
        label: "cessione scoperta",
        detail: `ceduto oltre gli strati per ${formatQuantity(row.short)}; ${formatQuantity(row.difference)} negli strati e non nel registro`,
      };
    case "negative":
      return {
        ok: false,
        label: "registro sotto zero",
        detail: `nel registro escono ${formatQuantity(row.registry_quantity.replace("-", ""))} in più di quante ne entrano`,
      };
    case "unbacked":
      return { ok: false, label: "saldo senza strato", detail: `${formatQuantity(row.difference.replace("-", ""))} nel registro senza strati` };
    default:
      return { ok: false, label: "strati oltre il registro", detail: `${formatQuantity(row.difference)} negli strati e non nel registro` };
  }
}

/** Gli avvisi del calcolo raggruppati per codice, con gli anni in cui cadono. */
export function warningGroups(warnings: TaxWarning[]): { code: string; text: string; years: number[] }[] {
  const groups = new Map<string, TaxWarning[]>();
  for (const warning of warnings) {
    const list = groups.get(warning.code) ?? [];
    list.push(warning);
    groups.set(warning.code, list);
  }
  return [...groups.entries()].map(([code, list]) => {
    const years = [...new Set(list.map((item) => item.year).filter((item): item is number => item != null))].sort();
    const count = list.length;
    let text: string;
    if (code === "crypto.lots_short") {
      const assets = [...new Set(list.map((item) => item.message.split(" ceduto oltre")[0]))];
      text = `${count === 1 ? "1 cessione" : `${count} cessioni`} oltre gli strati (${assets.join(", ")}): la parte scoperta ha costo zero.`;
    } else if (code === "crypto.value_missing") {
      text = `${count === 1 ? "1 operazione" : `${count} operazioni`} senza controvalore: un provento nasce a costo zero finché non lo valuti.`;
    } else if (code === "crypto.cost_split_differs") {
      text = `${count === 1 ? "1 ripartizione" : `${count} ripartizioni`} del costo indicata nell'origine diversa dal costo consumato.`;
    } else {
      text = count === 1 ? list[0].message : `${count} volte: ${list[0].message}`;
    }
    return { code, text, years };
  }).sort((a, b) => warningRank(a.code) - warningRank(b.code));
}

/** Prima ciò che cambia i numeri: cessioni scoperte, valori mancanti. */
const WARNING_ORDER = ["crypto.lots_short", "crypto.value_missing"];
const warningRank = (code: string) => (WARNING_ORDER.includes(code) ? WARNING_ORDER.indexOf(code) : WARNING_ORDER.length);

/** «entrato 100 = aperto 90 + ceduto 7 + uscito 3»: il controllo del costo in una riga. */
export function costCheckLine(check: { cost_entered_eur: number; open_cost_eur: number; realized_cost_eur: number; exited_cost_eur: number; orphan_cost_eur: number }): string {
  const parts = [`aperto ${formatCurrency(check.open_cost_eur)}`, `ceduto ${formatCurrency(check.realized_cost_eur)}`, `uscito ${formatCurrency(check.exited_cost_eur)}`];
  if (check.orphan_cost_eur) parts.push(`senza quantità ${formatCurrency(check.orphan_cost_eur)}`);
  return `entrato ${formatCurrency(check.cost_entered_eur)} = ${parts.join(" + ")}`;
}

/** La franchigia del 2023-2024 come barra: plusvalenze nette più proventi contro la soglia. */
export function ThresholdBar({ base, threshold, passed }: { base: number; threshold: number; passed: boolean }) {
  const share = Math.max(0, Math.min(1, base / threshold));
  return <span className="ctax-threshold" title={passed ? "Franchigia superata: tutto imponibile" : "Sotto la franchigia: nessuna imposta"}>
    <span className="small">{formatCurrency(base)} su {formatCurrency(threshold)}</span>
    <span className={`ctax-bar${passed ? " over" : ""}`}><span style={{ width: `${share * 100}%` }} /></span>
  </span>;
}
