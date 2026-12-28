import type { ApiAccessState, ApiTokenActivity, AuthUser } from "../types/auth";

/** Chi crea token per l'assistente: l'amministratore, e chi lui abilita. */
export function canUseAssistant(user: AuthUser | null | undefined): boolean {
  return Boolean(user && (user.role === "admin" || user.api_tokens_enabled));
}

const time = (moment: Date) => moment.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });

/** «fino alle 18:48», «fino a mezzanotte», «fino al 02/12 alle 16:48». */
export function openUntilLabel(openUntil: string, now: Date = new Date()): string {
  const until = new Date(openUntil);
  const sameDay = until.toDateString() === now.toDateString();
  if (until.getHours() === 0 && until.getMinutes() === 0) {
    const tomorrow = new Date(now);
    tomorrow.setDate(now.getDate() + 1);
    if (until.toDateString() === tomorrow.toDateString()) return "fino a mezzanotte";
  }
  if (sameDay) return `fino alle ${time(until)}`;
  const day = until.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit" });
  return `fino al ${day} alle ${time(until)}`;
}

/** Lo stato vero adesso: un'apertura a tempo scaduta vale come pausa. */
export function effectiveAccess(access: ApiAccessState | null, now: Date = new Date()): ApiAccessState["state"] {
  if (!access) return "paused";
  if (access.state === "timed" && (!access.open_until || new Date(access.open_until) <= now)) return "paused";
  return access.state;
}

export type ActivityGroup = ApiTokenActivity & { count: number };

/** Righe consecutive uguali in tutto quello che si mostra, nello stesso minuto, diventano una.
 *
 *  Un import scrive decine di righe nello stesso minuto; senza il percorso (la vista
 *  dell'amministratore) sono indistinguibili e sembrano doppioni. Il conteggio dice
 *  quante richieste erano, e resta ogni richiesta diversa per esito, area o percorso. */
export function groupActivity(rows: ApiTokenActivity[]): ActivityGroup[] {
  const groups: ActivityGroup[] = [];
  const same = (a: ApiTokenActivity, b: ApiTokenActivity) =>
    a.at.slice(0, 16) === b.at.slice(0, 16) && a.kind === b.kind && a.token_name === b.token_name
    && a.area === b.area && a.method === b.method && a.path === b.path && a.status === b.status
    && a.reason === b.reason;
  for (const row of rows) {
    const last = groups[groups.length - 1];
    if (last && same(last, row)) last.count += 1;
    else groups.push({ ...row, count: 1 });
  }
  return groups;
}
