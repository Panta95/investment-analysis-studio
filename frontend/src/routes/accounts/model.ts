import type { AccountSummary, InterestFrequency, Movement, MovementCategory, MovementOrigin } from "../../types/wealth";

export type AccountTab = "movements" | "broker" | "flows" | "settings";

export const ACCOUNT_TABS: { value: AccountTab; label: string }[] = [
  { value: "movements", label: "Movimenti" },
  { value: "broker", label: "Presso l'intermediario" },
  { value: "flows", label: "Entrate e uscite" },
  { value: "settings", label: "Impostazioni" }
];

export const FREQUENCIES: { value: InterestFrequency; label: string }[] = [
  { value: "monthly", label: "Mensile" },
  { value: "quarterly", label: "Trimestrale" },
  { value: "semiannual", label: "Semestrale" },
  { value: "annual", label: "Annuale" }
];

/** "Neutro" non vuol dire "poco importante": vuol dire che il movimento non è né un
 *  guadagno né un consumo, e che sommarlo a entrate o uscite falserebbe i totali. */
export const KIND_LABELS: Record<string, string> = {
  income: "Entrate",
  expense: "Uscite",
  neutral: "Né entrata né uscita"
};

/** Il pallino della categoria dice il verso: entrata, uscita o nessuno dei due. */
export const KIND_COLORS: Record<string, string> = {
  income: "var(--measured)",
  expense: "var(--estimate)",
  neutral: "var(--chart-cash)"
};

export const ORIGINS: { value: MovementOrigin; label: string }[] = [
  { value: "transaction", label: "Operazioni" },
  { value: "tax", label: "Imposte" },
  { value: "transfer", label: "Giroconti" },
  { value: "manual", label: "A mano" }
];

export function originOf(movement: Movement): MovementOrigin {
  if (movement.transaction_id) return "transaction";
  if (movement.tax_settlement_id) return "tax";
  if (movement.transfer_group) return "transfer";
  return "manual";
}

/** L'etichetta leggibile di una categoria. Le righe vecchie possono portare un valore
 *  che non è più in elenco: si mostra com'è, invece di far sparire il movimento. */
export function categoryOf(value: string | null | undefined, categories: MovementCategory[]) {
  if (!value) return { label: "—", kind: "neutral" };
  const found = categories.find((item) => item.value === value);
  return { label: found?.label ?? value, kind: found?.kind ?? "neutral" };
}

/** Quanto costa un eseguito: min(max(% × importo, minimo), massimo) + fissa.
 *  Il massimo vuoto è "nessun tetto", che è diverso da un tetto a zero. */
export function tradeCost(amount: number, fees: Pick<AccountSummary, "fee_fixed" | "fee_pct" | "fee_min" | "fee_max">): number {
  const variable = Math.max((fees.fee_pct / 100) * amount, fees.fee_min);
  const capped = fees.fee_max == null ? variable : Math.min(variable, fees.fee_max);
  return Math.round((capped + fees.fee_fixed) * 100) / 100;
}

export function hasFees(fees: Pick<AccountSummary, "fee_fixed" | "fee_pct" | "fee_min" | "fee_max">): boolean {
  return Boolean(fees.fee_fixed || fees.fee_pct || fees.fee_min || fees.fee_max);
}
