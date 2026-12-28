import { reportClientEvent } from "./telemetry";

/* Il valore che non c'e' si scrive in due modi, con due significati:
   - "n.d." (MISSING) e' un dato che dovrebbe esserci ma manca: un prezzo non
     scaricato, una cifra non calcolabile. Lo restituiscono i formattatori qui
     sotto quando ricevono null o un numero non finito.
   - "—" (NOT_APPLICABLE) e' un campo che non si applica o resta vuoto per
     scelta: nessun obiettivo, nessun ordine, nessuna data di valuta.
   Il trattino corto "-" non si usa. */
export const MISSING = "n.d.";
export const NOT_APPLICABLE = "—";
const numberFormatters = new Map<string, Intl.NumberFormat>();

/* Le migliaia sono sempre separate, anche sotto i diecimila: "9.063,03 €", non
   "9063,03 €". In it-IT il raggruppamento predefinito ("min2") salta i numeri a
   quattro cifre, e in una colonna 9063 accanto a 12.400 si legge male. */
const GROUPING = { useGrouping: "always" } as const;

function formatterFor(decimals: number): Intl.NumberFormat {
  const key = String(decimals);
  let formatter = numberFormatters.get(key);
  if (!formatter) {
    formatter = new Intl.NumberFormat("it-IT", {
      ...GROUPING,
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals
    });
    numberFormatters.set(key, formatter);
  }
  return formatter;
}

export function formatNumber(value: unknown, decimals = 2): string {
  const numeric = Number(value);
  if (value == null || value === "" || !Number.isFinite(numeric)) return MISSING;
  return formatterFor(decimals).format(numeric);
}

const currencyFormatters = new Map<string, Intl.NumberFormat>();

/** Importo in valuta (default EUR) con locale it-IT, es. "1.234,56 €". */
export function formatCurrency(value: unknown, currency = "EUR"): string {
  const numeric = Number(value);
  if (value == null || value === "" || !Number.isFinite(numeric)) return MISSING;
  let formatter = currencyFormatters.get(currency);
  if (!formatter) {
    formatter = new Intl.NumberFormat("it-IT", {
      ...GROUPING,
      style: "currency",
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2
    });
    currencyFormatters.set(currency, formatter);
  }
  return formatter.format(numeric);
}

/** Prezzo con decimali adattivi: minimo 2, fino a 5. Gli eseguiti su strumenti
 *  monetari o obbligazionari usano piu' precisione di quella che ha senso
 *  stampare su un controvalore. */
const priceFormatter = new Intl.NumberFormat("it-IT", {
  ...GROUPING,
  minimumFractionDigits: 2,
  maximumFractionDigits: 5
});

export function formatPrice(value: unknown): string {
  const numeric = Number(value);
  if (value == null || value === "" || !Number.isFinite(numeric)) return MISSING;
  return priceFormatter.format(numeric);
}

export function formatInteger(value: unknown): string {
  const numeric = Number(value);
  if (value == null || value === "" || !Number.isFinite(numeric)) return MISSING;
  return formatterFor(0).format(Math.round(numeric));
}

/** Percentuale con decimali adattivi: 4 sotto l'1% per non perdere i pesi piccoli. */
export function formatWeight(value: number): string {
  const decimals = Math.abs(value) < 1 && value !== 0 ? 4 : 2;
  return formatPercent(value, decimals);
}

export function formatPercent(value: unknown, decimals = 2): string {
  const formatted = formatNumber(value, decimals);
  return formatted === MISSING ? formatted : `${formatted}%`;
}

/** Il segno di una cifra: zero e "n.d." restano neutri. */
export function signOf(value: unknown): "gain" | "loss" | "neutral" {
  const numeric = Number(value);
  if (value == null || value === "" || !Number.isFinite(numeric)) return "neutral";
  // Sotto il mezzo centesimo la cifra stampata e' zero: niente colore ne' segno.
  if (Math.abs(numeric) < 0.005) return "neutral";
  return numeric > 0 ? "gain" : "loss";
}

/** Il segno esplicito davanti a una cifra gia' formattata: "+", oppure il meno
 *  tipografico "−" al posto del trattino. */
function withSign(value: unknown, formatted: string): string {
  if (formatted === MISSING) return formatted;
  const sign = signOf(value);
  const bare = formatted.replace(/^[-−]/, "");
  return sign === "gain" ? `+${bare}` : sign === "loss" ? `−${bare}` : bare;
}

/** Importo con il segno sempre scritto: "+9.063,03 €", "−412,10 €", "0,00 €". */
export function formatSignedCurrency(value: unknown, currency = "EUR"): string {
  return withSign(value, formatCurrency(value, currency));
}

/** Percentuale con il segno sempre scritto: "+27,70%", "−3,10%". */
export function formatSignedPercent(value: unknown, decimals = 2): string {
  return withSign(value, formatPercent(value, decimals));
}

export function formatDate(value: unknown): string {
  if (!value) return MISSING;
  const date = new Date(`${String(value)}T00:00:00`);
  if (Number.isNaN(date.getTime())) return MISSING;
  return date.toLocaleDateString("it-IT");
}

/** Solo ore e minuti, nell'ora locale: "17:35". */
export function formatTime(value: unknown): string {
  if (!value) return MISSING;
  const date = new Date(String(value));
  if (Number.isNaN(date.getTime())) return MISSING;
  return date.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
}

export function formatDateTime(value: unknown): string {
  if (!value) return MISSING;
  const text = String(value);
  const date = new Date(text.includes("T") ? text : `${text}T00:00:00`);
  if (Number.isNaN(date.getTime())) return MISSING;
  return date.toLocaleString("it-IT", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit"
  });
}

export function emptyToNull(value: string | null | undefined): string | null {
  const trimmed = String(value ?? "").trim();
  return trimmed ? trimmed : null;
}

export function numberOrNull(value: string): number | null {
  if (!value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export function numberOrDefault(value: string, fallback: number, minimum = 0): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= minimum ? parsed : fallback;
}

/** "1 titolo", "2 titoli". Il plurale sbagliato si nota, e fa sembrare sciatto il resto. */
export function plural(count: number, singular: string, many: string): string {
  return `${formatInteger(count)} ${count === 1 ? singular : many}`;
}

export function errorMessage(error: unknown): string {
  reportClientEvent("handled", error);
  if (error instanceof Error && error.name === "AbortError") return "";
  return error instanceof Error ? error.message : "Operazione non riuscita.";
}
