import { getOrganization, saveOrganization } from "../../api/organization";
import { createPortfolio, getPortfolio } from "../../api/portfolios";
import type { PortfolioDetail } from "../../types/portfolio";

/** Una copia del modello con " (copia)" nel nome: pesi, categorie, ordine e,
 *  per un modello per strumenti, le categorie dei suoi strumenti. */
export async function duplicateModelById(id: string): Promise<PortfolioDetail> {
  const source = await getPortfolio(id);
  const copy = await createPortfolio({
    name: `${source.name} (copia)`.slice(0, 160),
    description: source.description ?? null,
    kind: source.kind,
    construction_mode: source.construction_mode,
    categories: source.categories,
    category_sort: source.category_sort,
    position_sort: source.position_sort,
    allocation_mode: source.allocation_mode,
    rebalancing: source.rebalancing,
    target_amount: source.target_amount ?? null,
    account_id: null,
    positions: source.positions.map((position) => ({
      card_id: position.card_id,
      shares: position.shares ?? null,
      weight_pct: source.construction_mode === "categories" ? null : position.weight_pct ?? null,
      enabled: position.enabled,
      category_id: position.category_id ?? null,
      relative_weight_pct: position.relative_weight_pct ?? null,
      absolute_weight_pct: position.absolute_weight_pct ?? null,
      sort_order: position.sort_order,
    })),
  });
  // Le categorie degli strumenti di un modello per strumenti stanno nella sua
  // organizzazione: la copia le eredita, così la composizione resta uguale.
  if (source.construction_mode !== "categories") {
    const organization = await getOrganization(source.id);
    if (Object.keys(organization.assignments).length) {
      const target = await getOrganization(copy.id);
      await saveOrganization(copy.id, {
        assignments: organization.assignments, group_order: target.group_order,
        category_sort: target.category_sort, position_sort: target.position_sort,
      }, target.revision);
    }
  }
  return copy;
}
