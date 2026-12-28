import { describe, expect, it } from "vitest";
import { aggregatePerformance } from "../lib/equivalents";
import type { PositionPerformance } from "../types/wealth";

const position = (card_id: string, market_value: number | null, cost_basis: number, unrealized_pnl: number | null): PositionPerformance => ({
  card_id, card_name: card_id, quantity: 1, cost_basis, market_value, unrealized_pnl, realized_pnl: 1, dividends: 2, accrued_interest: 0, taxes_paid: 0, warnings: [`nota ${card_id}`]
});
const group = { id: "equivalenti:w", name: "MSCI World", card_ids: ["a", "b"] };

describe("Equivalent positions", () => {
  it("sum the members in one row and keep them for the detail", () => {
    const [other, pooled] = aggregatePerformance([position("a", 300, 200, 100), position("x", 50, 50, 0), position("b", 200, 250, -50)], [group]);
    expect(other.card_id).toBe("x");
    expect(pooled).toMatchObject({ card_id: "equivalenti:w", card_name: "MSCI World", market_value: 500, cost_basis: 450, unrealized_pnl: 50, realized_pnl: 2, dividends: 4 });
    expect(pooled.unrealized_pnl_pct).toBeCloseTo(50 / 450 * 100);
    expect(pooled.members?.map(m => m.card_id)).toEqual(["a", "b"]);
    expect(pooled.warnings).toEqual(["nota a", "nota b"]);
  });
  it("leave the sum unknown when a member has no value, and skip groups not held", () => {
    const [pooled] = aggregatePerformance([position("a", null, 200, null), position("b", 200, 250, -50)], [group, { id: "equivalenti:z", name: "Z", card_ids: ["z"] }]);
    expect(pooled.market_value).toBeNull();
    expect(pooled.unrealized_pnl).toBeNull();
    expect(aggregatePerformance([position("z0", 1, 1, 0)], [group])).toHaveLength(1);
  });
});
