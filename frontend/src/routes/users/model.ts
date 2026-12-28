import { formatNumber, formatTime } from "../../lib/format";

export type UsersTab = "utenti" | "persone" | "backup";

export const USERS_TABS: { value: UsersTab; label: string }[] = [
  { value: "utenti", label: "Utenti" },
  { value: "persone", label: "Persone gestite" },
  { value: "backup", label: "Backup" }
];

export function parseUsersTab(value: string | null): UsersTab {
  return USERS_TABS.some((tab) => tab.value === value) ? value as UsersTab : "utenti";
}

const sameDay = (a: Date, b: Date) =>
  a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

/** "oggi alle 18:30", "ieri alle 18:30", "02/11/2026 alle 18:30". */
export function formatWhen(value: string | null | undefined, now = new Date()): string {
  if (!value) return "mai";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "n.d.";
  const time = formatTime(value);
  if (sameDay(date, now)) return `oggi alle ${time}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameDay(date, yesterday)) return `ieri alle ${time}`;
  return `${date.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit", year: "numeric" })} alle ${time}`;
}

/** Dimensione di un file: "48,6 MB", "1,2 GB", "820 kB". */
export function formatSize(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return "n.d.";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${formatNumber(mb / 1024, 1)} GB`;
  if (mb >= 1) return `${formatNumber(mb, 1)} MB`;
  return `${formatNumber(bytes / 1024, 0)} kB`;
}

export const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;
