import type { EquivalentRef } from "./equivalents";

export type CategoryId = "equity" | "bonds" | "balanced" | "certificates" | "diversifiers" | "commodities" | "tactical" | "cash";
export interface PortfolioCategory { id: string; label: string }
export interface OrganizationValues {
  assignments: Record<string, CategoryId>;
  /** La categoria scelta per un gruppo di strumenti equivalenti: vale per tutti i membri. */
  group_assignments?: Record<string, CategoryId>;
  group_order: string[];
  category_sort: "manual" | "weight";
  position_sort: "desc" | "asc" | "name";
}
export interface PortfolioOrganization extends OrganizationValues {
  portfolio_id: string;
  revision: number;
  categories: PortfolioCategory[];
  /** La categoria predefinita delle schede che il portafoglio non classifica. */
  default_assignments?: Record<string, CategoryId>;
  /** I gruppi di strumenti equivalenti dell'utente (solo nei portafogli reali). */
  equivalents?: EquivalentRef[];
  /** La categoria che vale per ogni gruppo; null se i membri non concordano e non c'e' una scelta. */
  group_categories?: Record<string, CategoryId | null>;
  /** Le categorie diverse dei membri, per i gruppi da risolvere. */
  group_conflicts?: Record<string, CategoryId[]>;
}
