import type { DownloadActivity } from "../types/downloadActivity";

const KINDS: Record<string, string> = {
  history: "prezzi storici",
  quotes: "quotazioni",
  holdings: "composizioni",
  fx: "cambi",
  crypto: "prezzi delle cripto",
  crypto_balances: "saldi delle cripto",
};

/** Quanti nomi si scrivono prima di "e altri N". */
const NAMES_SHOWN = 3;

interface DownloadLine {
  /** "Scarico prezzi storici e quotazioni" */
  title: string;
  /** "VWCE, SWDA e altri 2"; vuoto fra una voce e l'altra di un lotto. */
  names: string;
  /** "2 di 5", "altri 3 in coda" o vuoto. */
  progress: string;
  /** Da 0 a 1 quando c'è un lotto con un totale noto, per la barretta. */
  share: number | null;
}

function joinItalian(parts: string[]): string {
  if (parts.length <= 1) return parts.join("");
  return `${parts.slice(0, -1).join(", ")} e ${parts[parts.length - 1]}`;
}

/** Il testo della fascia, o null quando non si scarica niente. */
export function downloadLine(activity: DownloadActivity | null): DownloadLine | null {
  if (!activity || (!activity.busy && !activity.running.length)) return null;
  const kinds = [...new Set(activity.running.map((item) => KINDS[item.activity] ?? item.activity))];
  const labels = [...new Set(activity.running.map((item) => item.label))];
  const names = labels.length > NAMES_SHOWN
    ? `${labels.slice(0, NAMES_SHOWN).join(", ")} e altri ${labels.length - NAMES_SHOWN}`
    : labels.join(", ");
  const total = activity.total;
  let progress = "";
  let share: number | null = null;
  if (total > 0) {
    // La voce in corso è quella dopo le finite.
    progress = `${Math.min(activity.done + 1, total)} di ${total}`;
    share = Math.min(activity.done / total, 1);
  } else if (activity.pending > 0) {
    progress = `altri ${activity.pending} in coda`;
  }
  return {
    title: kinds.length ? `Scarico ${joinItalian(kinds)}` : "Aggiornamento in corso",
    names,
    progress,
    share,
  };
}
