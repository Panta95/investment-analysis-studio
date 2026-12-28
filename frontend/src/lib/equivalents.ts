import type { EquivalentRef } from "../types/equivalents";
import type { PositionPerformance } from "../types/wealth";

/** Una posizione, o un gruppo di strumenti equivalenti con i suoi membri. */
export interface GroupedPosition extends PositionPerformance {
  /** Presente solo per un gruppo: le posizioni dei membri, ciascuna col suo rendimento. */
  members?: PositionPerformance[];
}

const sum = (values: (number | null | undefined)[]) =>
  values.some(v => v == null) ? null : values.reduce<number>((total, v) => total + (v as number), 0);

/**
 * I membri posseduti di ogni gruppo in una riga sola, come li vedono target e
 * ribilanciamento. Si sommano controvalore, carico e risultati; quantita' e prezzi
 * no, perche' sono di strumenti diversi. Un valore ignoto rende ignota la somma.
 */
export function aggregatePerformance(positions: PositionPerformance[], equivalents: EquivalentRef[]): GroupedPosition[] {
  const owner = new Map(equivalents.flatMap(g => g.card_ids.map(id => [id, g] as const)));
  const members = new Map<string, PositionPerformance[]>();
  const result: GroupedPosition[] = [];
  for (const position of positions) {
    const group = owner.get(position.card_id);
    if (!group) { result.push(position); continue; }
    if (!members.has(group.id)) members.set(group.id, []);
    members.get(group.id)!.push(position);
  }
  for (const group of equivalents) {
    const held = members.get(group.id);
    if (!held?.length) continue;
    const cost = held.reduce((total, p) => total + p.cost_basis, 0);
    const unrealized = sum(held.map(p => p.unrealized_pnl));
    result.push({
      card_id: group.id,
      card_name: group.name,
      quantity: 0,
      cost_basis: cost,
      market_value: sum(held.map(p => p.market_value)),
      unrealized_pnl: unrealized,
      unrealized_pnl_pct: unrealized != null && cost > 0 ? unrealized / cost * 100 : null,
      realized_pnl: held.reduce((total, p) => total + p.realized_pnl, 0),
      dividends: held.reduce((total, p) => total + p.dividends, 0),
      coupons: held.reduce((total, p) => total + (p.coupons ?? 0), 0),
      accrued_interest: held.reduce((total, p) => total + p.accrued_interest, 0),
      taxes_paid: held.reduce((total, p) => total + p.taxes_paid, 0),
      warnings: [...new Set(held.flatMap(p => p.warnings))],
      members: held
    });
  }
  return result;
}
