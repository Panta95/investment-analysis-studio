/** Quanto se ne possiede oggi in un portafoglio reale (nominale, per un'obbligazione). */
export interface MemberHolding { portfolio_id: string; portfolio_name: string; quantity: number }
export interface EquivalentMember {
  card_id: string; name: string | null; isin: string | null; instrument_type: string | null; currency: string | null;
  holdings: MemberHolding[];
}
/** Un obiettivo che usa il gruppo: dove conta (categoria e peso dentro di essa) e,
 *  se nomina un membro al posto del gruppo, quale. */
export interface LinkedTarget { id: string; name: string; category_id?: string | null; weight_pct?: number | null; via_card_id?: string | null }
export interface EquivalentGroupValues { name: string; card_ids: string[] }
export interface EquivalentGroup {
  id: string; name: string; revision: number; created_at: string; updated_at: string;
  members: EquivalentMember[];
  /** I target che usano il gruppo, direttamente o tramite un suo membro. */
  targets: LinkedTarget[];
  /** Solo dopo un salvataggio: cio' che il cambio ha toccato altrove. */
  warnings: string[];
}
/** Il gruppo come lo vedono i calcoli: chi ne fa parte. */
export interface EquivalentRef { id: string; name: string; card_ids: string[] }
