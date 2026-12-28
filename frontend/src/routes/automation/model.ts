import type { PillTone } from "../../components/ui/Pill";
import { formatTime } from "../../lib/format";
import type { AutomationActivity, AutomationCard } from "../../types/automation";

export type AutomationTab = "stato" | "strumenti" | "registro" | "impostazioni";

export const AUTOMATION_TABS: { value: AutomationTab; label: string }[] = [
  { value: "stato", label: "Stato" },
  { value: "strumenti", label: "Strumenti" },
  { value: "registro", label: "Registro" },
  { value: "impostazioni", label: "Impostazioni" }
];

export function parseAutomationTab(value: string | null): AutomationTab {
  return AUTOMATION_TABS.some((tab) => tab.value === value) ? value as AutomationTab : "stato";
}

export const TARGETS: Record<string, string> = {
  history: "Storico",
  quotes: "Prezzo corrente",
  fx: "Cambi",
  holdings: "Holdings",
  crypto_prices: "Prezzi cripto",
  crypto_balances: "Saldi cripto",
  backup: "Backup"
};

export const STATUSES: Record<string, [string, PillTone]> = {
  running: ["In corso", "info"],
  updated: ["Aggiornato", "measured"],
  unchanged: ["Invariato", "neutral"],
  pending: ["In attesa del provider", "estimate"],
  skipped: ["Non necessario", "neutral"],
  unavailable: ["Non disponibile", "estimate"],
  error: ["Errore", "loss"],
  interrupted: ["Interrotto, da recuperare", "loss"]
};

const MARKETS: Record<string, string> = {
  XMIL: "Milano", XNYS: "New York", NASDAQ: "Nasdaq", XETR: "Xetra", XFRA: "Francoforte", XLON: "Londra",
  XPAR: "Parigi", XAMS: "Amsterdam", XSWX: "Zurigo", XHKG: "Hong Kong", XTKS: "Tokyo"
};

export const marketName = (name: string) => MARKETS[name] ?? name;
export const marketLabel = (name: string) => MARKETS[name] ? `${MARKETS[name]} (${name})` : name;

export const WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"];

/** L'esito in miniatura di un tipo per uno strumento: S, P, H. */
export type Mini = "ok" | "wait" | "ko" | "off" | "none";

function miniOutcome(activity: AutomationActivity | undefined, applies: boolean): Mini {
  if (!applies) return "off";
  if (!activity) return "none";
  if (activity.status === "error" || activity.status === "interrupted") return "ko";
  if (activity.status === "pending" || activity.status === "running" || activity.status === "unavailable") return "wait";
  return "ok";
}

const QUOTED = new Set(["stock", "etf", "certificate"]);

/** Gli esiti S, P, H di uno strumento, spenti dove il tipo non si applica. */
export function cardOutcomes(card: AutomationCard): [Mini, Mini, Mini] {
  const find = (target: string) => card.activities.find((activity) => activity.target === target);
  const holdings = ["etf", "fund"].includes(card.instrument_type) && (card.holdings_download_policy ?? "enabled") === "enabled";
  return [
    miniOutcome(find("history"), true),
    miniOutcome(find("quotes"), QUOTED.has(card.instrument_type)),
    miniOutcome(find("holdings"), holdings)
  ];
}

export interface Watch {
  card: AutomationCard;
  tone: "loss" | "estimate";
  reason: string;
  /** Cosa fare: aprire la Diagnostica, scegliere il mercato o aspettare. */
  action: "diagnostics" | "market" | "wait";
}

/** Gli strumenti da guardare: errori, attese del provider, mercato non riconosciuto. */
export function watchList(cards: AutomationCard[]): Watch[] {
  const result: Watch[] = [];
  for (const card of cards) {
    const failed = card.activities.find((activity) => activity.status === "error" || activity.status === "interrupted");
    const waiting = card.activities.find((activity) => activity.status === "pending");
    if (card.calendar_error) {
      result.push({ card, tone: "loss", reason: card.calendar_error, action: "market" });
    } else if (failed) {
      result.push({ card, tone: "loss", reason: `${TARGETS[failed.target] ?? failed.target}: ${failed.message ?? "errore"}`, action: "diagnostics" });
    } else if (card.fallback) {
      result.push({ card, tone: "estimate", reason: "Listing non riconosciuto: calendario predefinito", action: "market" });
    } else if (waiting) {
      result.push({ card, tone: "estimate", reason: `${TARGETS[waiting.target] ?? waiting.target}: ${waiting.message ?? "in attesa del provider"}`, action: "wait" });
    }
  }
  return result.sort((a, b) => (a.tone === b.tone ? 0 : a.tone === "loss" ? -1 : 1));
}

const sameDay = (a: Date, b: Date) =>
  a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

/** "17:15", "domani 03:00", "lun 09/11 19:00", "—". */
export function formatMoment(value: string | null | undefined, now = new Date()): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const time = formatTime(value);
  if (sameDay(date, now)) return `oggi ${time}`;
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  if (sameDay(date, tomorrow)) return `domani ${time}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameDay(date, yesterday)) return `ieri ${time}`;
  const day = date.toLocaleDateString("it-IT", { weekday: "short", day: "2-digit", month: "2-digit" }).replace(",", "");
  return `${day} ${time}`;
}

export const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;
