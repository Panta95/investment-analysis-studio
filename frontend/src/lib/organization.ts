import type { ExposureItem } from "../components/ExposureList";
import type { ShareItem } from "../components/ShareBars";
import type { CompositionDonuts } from "./modelAllocation";
import type { CategoryId, OrganizationValues, PortfolioOrganization } from "../types/organization";

/** Le categorie fisse, come il catalogo del backend e nel suo ordine. */
export const PORTFOLIO_CATEGORIES: { id: CategoryId; label: string }[] = [
  { id: "equity", label: "Azionario" },
  { id: "bonds", label: "Obbligazionario" },
  { id: "balanced", label: "Bilanciati" },
  { id: "certificates", label: "Certificati" },
  { id: "diversifiers", label: "Diversificatori" },
  { id: "commodities", label: "Materie prime" },
  { id: "tactical", label: "Tattico" },
  { id: "cash", label: "Liquidità" }
];
export const categoryLabel = (id: string | null | undefined) =>
  PORTFOLIO_CATEGORIES.find(c => c.id === id)?.label ?? "Da classificare";

export interface OrganizablePosition {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  canonical_symbol?: string | null;
  market_value?: number | null;
  weight_pct?: number | null;
  enabled?: boolean;
}
export interface WeightedPosition<T> { position: T; portfolioPct: number | null; categoryPct: number | null; basis: number | null }
export interface PositionGroup<T> {
  id: string;
  rows: WeightedPosition<T>[];
  value: number | null;
  pct: number | null;
  partial: boolean;
  count: number;
}

const finite = (n: number | null | undefined) => n != null && Number.isFinite(n) ? n : null;
const percent = (part: number | null, total: number) => part != null && total > 0 ? part / total * 100 : null;

type GroupedOrganization = OrganizationValues & Partial<Pick<PortfolioOrganization, "default_assignments" | "equivalents" | "group_categories">>;

/**
 * La categoria che vale per ogni scheda, come la calcola il backend: la scelta del
 * portafoglio, se no la predefinita; i membri di un gruppo di equivalenti stanno
 * nella categoria del gruppo, o fra i da classificare se il gruppo non ne ha una.
 */
export function effectiveAssignments(organization: GroupedOrganization): Record<string, string> {
  const assignments: Record<string, string> = { ...organization.default_assignments, ...organization.assignments };
  for (const group of organization.equivalents ?? []) {
    const category = organization.group_categories?.[group.id];
    for (const id of [group.id, ...group.card_ids]) {
      if (category) assignments[id] = category; else delete assignments[id];
    }
  }
  return assignments;
}

/** Pure shared calculation: no account cash or disabled rows. */
export function groupPositions<T extends OrganizablePosition>(positions: T[], organization: GroupedOrganization, mode: "shares" | "weight"): PositionGroup<T>[] {
  const active = positions.filter(p => p.enabled !== false);
  const assignments = effectiveAssignments(organization);
  const basis = (p: T) => finite(mode === "weight" ? p.weight_pct : p.market_value);
  const total = active.reduce((sum, p) => sum + (basis(p) ?? 0), 0);
  const leaf = (id: string): PositionGroup<T> => {
    const members = active.filter(p => (assignments[p.card_id] ?? "unclassified") === id);
    const known = members.map(basis).filter((n): n is number => n != null);
    const subtotal = known.reduce((a, b) => a + b, 0);
    const rows = members.map(position => ({ position, basis: basis(position), portfolioPct: percent(basis(position), total), categoryPct: percent(basis(position), subtotal) }));
    rows.sort((a, b) => {
      if ((a.basis == null) !== (b.basis == null)) return a.basis == null ? 1 : -1;
      const byName = (a.position.card_name ?? a.position.card_id).localeCompare(b.position.card_name ?? b.position.card_id, "it") || a.position.card_id.localeCompare(b.position.card_id);
      if (organization.position_sort === "name") return byName;
      return ((a.basis ?? 0) - (b.basis ?? 0)) * (organization.position_sort === "asc" ? 1 : -1) || byName;
    });
    return { id, rows, value: known.length ? subtotal : null, pct: known.length ? percent(subtotal, total) : null, count: members.length, partial: known.length < members.length };
  };
  const order = (groups: PositionGroup<T>[]) => organization.category_sort === "weight" ? groups.sort((a, b) => (b.pct ?? -1) - (a.pct ?? -1)) : groups;
  const groups = organization.group_order.map(leaf).filter(g => g.count);
  const unclassified = leaf("unclassified");
  return [...order(groups), ...(unclassified.count ? [unclassified] : [])];
}

/** I gruppi come barre: la categoria e, sotto, i suoi strumenti, in % del portafoglio. */
export function groupComposition<T extends OrganizablePosition>(groups: PositionGroup<T>[], labels: Record<string, string>, mode: "shares" | "weight"): ShareItem[] {
  return groups.flatMap(g => [
    { key: g.id, label: labels[g.id] ?? g.id, pct: g.pct, value: mode === "shares" ? g.value : undefined, group: true },
    ...g.rows.map(r => ({ key: `${g.id}:${r.position.card_id}`, label: r.position.card_name ?? r.position.card_id, pct: r.portfolioPct,
      value: mode === "shares" ? r.position.market_value ?? null : undefined, depth: 1,
      share: r.categoryPct, shareLabel: "della categoria" }))
  ]);
}


/**
 * I gruppi come ciambelle, le stesse del modello: categorie e strumenti sul
 * portafoglio, poi l'interno di ogni categoria. Un peso ignoto non e' uno zero da
 * disegnare: resta fuori, e l'avviso di valorizzazione parziale lo dice.
 */
export function groupDonuts<T extends OrganizablePosition>(groups: PositionGroup<T>[], labels: Record<string, string>): CompositionDonuts {
  const byWeight = (items: ExposureItem[]) => items.filter(i => i.weight > 0).sort((a, b) => b.weight - a.weight);
  const name = (p: T) => p.card_name ?? p.card_id;
  return {
    categories: byWeight(groups.map(g => ({ label: labels[g.id] ?? g.id, weight: g.pct ?? 0, count: g.count }))),
    instruments: byWeight(groups.flatMap(g => g.rows.map(r => ({ label: name(r.position), weight: r.portfolioPct ?? 0, count: 0 })))),
    groups: groups.map(g => ({ id: g.id, name: labels[g.id] ?? g.id, weight: g.pct ?? 0,
      items: byWeight(g.rows.map(r => ({ label: name(r.position), weight: r.categoryPct ?? 0, count: 0 }))) }))
  };
}
