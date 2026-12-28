import { formatCurrency, formatDate, formatNumber, plural } from "../../lib/format";
import type { PortfolioTodo, RealPortfolioCard } from "../../types/portfolio";

/** Che cosa fa il pulsante di una voce: porta a una pagina o aggiorna qualcosa qui. */
export type TodoAction =
  | { label: string; to: string }
  | { label: string; refresh: "prices" | "holdings" };

interface TodoLine {
  key: string;
  /** "warn" chiede di fare qualcosa (ambra), "info" ricorda una cosa lasciata a metà. */
  tone: "warn" | "info";
  title: string;
  /** La parte in grassetto del titolo, prima dei due punti. */
  lead: string;
  detail?: string;
  action: TodoAction;
}

/** "28/10": giorno e mese, l'anno è quasi sempre quello in corso. */
export function shortDate(iso: string | null | undefined): string {
  const date = iso ? new Date(`${iso.slice(0, 10)}T00:00:00`) : null;
  if (!date || Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit" });
}
const short = shortDate;

/** Le voci "Da fare" di un portafoglio, come le scrive la card. */
export function todoLines(card: RealPortfolioCard): TodoLine[] {
  const base = `/portfolios/real/${card.id}`;
  return card.todo.map((item, index) => line(item, base, card, index));
}

function line(item: PortfolioTodo, base: string, card: RealPortfolioCard, index: number): TodoLine {
  const key = `${item.kind}-${index}`;
  switch (item.kind) {
    case "import_draft":
      return {
        key, tone: "info", lead: "Importazione in bozza",
        title: `${plural(item.rows_to_work, "riga da lavorare", "righe da lavorare")}`,
        detail: `Caricata il ${short(item.created_at)} · ${plural(item.document_count, "documento", "documenti")}`,
        action: { label: "Riprendi", to: `${base}/imports?batch=${encodeURIComponent(item.batch_id)}` },
      };
    case "coupon": {
      const [first] = item.coupons;
      const one = item.count === 1 && first;
      return {
        key, tone: "warn",
        lead: one ? `Cedola ${first.card_name ? `di ${first.card_name} ` : ""}attesa e non trovata` : `${item.count} cedole attese e non trovate`,
        title: one ? `attesa il ${short(first.coupon_date)}` : item.coupons.map((c) => c.card_name).filter(Boolean).join(", "),
        detail: "Carica la contabile, o segna che non l'hai ricevuta",
        action: { label: "Controlla", to: `${base}?tab=transactions` },
      };
    }
    case "stale_prices":
      return {
        key, tone: "warn", lead: `Prezzi fermi al ${short(item.price_date)}`,
        title: `da ${plural(item.age_days, "giorno", "giorni")}`,
        detail: "Il valore del portafoglio non è di oggi",
        action: { label: "Aggiorna", refresh: "prices" },
      };
    case "lagging_prices": {
      const [first] = item.positions;
      return {
        key, tone: "warn",
        lead: item.count === 1 && first ? `Prezzo ${first.card_name ? `di ${first.card_name} ` : ""}fermo al ${short(first.price_date)}` : `${item.count} prezzi rimasti indietro`,
        title: item.count === 1 ? "" : item.positions.map((p) => p.card_name).filter(Boolean).join(", "),
        detail: "Gli altri prezzi del portafoglio sono più recenti",
        action: { label: "Aggiorna", refresh: "prices" },
      };
    }
    case "stale_holdings":
      return {
        key, tone: "warn", lead: item.count === 1 ? "Composizione di un fondo ferma" : `${item.count} composizioni di fondi ferme`,
        title: "", detail: "Esposizioni e sovrapposizioni usano dati vecchi",
        action: { label: "Aggiorna", refresh: "holdings" },
      };
    case "no_target":
      return {
        key, tone: "info", lead: "Nessun obiettivo",
        title: "Posizioni non mostra pesi obiettivo né bande",
        action: { label: "Assegnalo", to: `${base}?tab=actions` },
      };
    case "out_of_band": {
      const amount = item.delta_value != null ? Math.abs(item.delta_value) : null;
      const verb = (item.delta_value ?? 0) > 0 ? "da comprare" : "da vendere";
      const band = item.band_pp != null ? ` ± ${formatNumber(item.band_pp, item.band_pp % 1 ? 1 : 0)}` : "";
      return {
        key, tone: "warn", lead: `${item.label} ${item.direction} la banda`,
        title: `${formatNumber(item.actual_pct ?? 0, 1)} % contro ${formatNumber(item.target_pct ?? 0, item.target_pct != null && item.target_pct % 1 ? 1 : 0)} %${band}`,
        detail: [card.target?.name ? `Obiettivo ${card.target.name}` : null, amount ? `circa ${formatCurrency(amount)} ${verb}` : null].filter(Boolean).join(" · "),
        action: { label: "Pianificazione", to: `${base}?tab=actions` },
      };
    }
    case "out_of_band_more":
      return {
        key, tone: "warn", lead: `Altre ${item.count} voci fuori banda`, title: "",
        action: { label: "Pianificazione", to: `${base}?tab=actions` },
      };
  }
}

export type SortKey = "work" | "value" | "name";

/** "Da fare prima": più voci prima, a pari voci il valore più alto. */
export function sortCards(cards: RealPortfolioCard[], by: SortKey): RealPortfolioCard[] {
  const value = (card: RealPortfolioCard) => card.market_value ?? 0;
  return [...cards].sort((a, b) => by === "name" ? a.name.localeCompare(b.name, "it")
    : by === "value" ? value(b) - value(a)
      : b.todo.length - a.todo.length || value(b) - value(a));
}

const LAST_TYPES: Record<string, string> = {
  buy: "acquisto", sell: "vendita", redemption: "rimborso", dividend: "provento", split: "split", transfer_in: "trasferimento in ingresso",
};

/** "acquisto IEGA il 28/10": l'ultima operazione in una riga. */
export function lastOperation(card: RealPortfolioCard): string | null {
  const last = card.last_transaction;
  if (!last) return null;
  return `${LAST_TYPES[last.type] ?? last.type}${last.card_name ? ` ${last.card_name}` : ""} il ${formatDate(last.trade_date)}`;
}
