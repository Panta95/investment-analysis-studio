import { describe, expect, it } from "vitest";
import { targetKey, targetOptions, targetSelection } from "../lib/targetOptions";
describe("target options", () => {
  it("keeps categories targets and instrument models apart", () => {
    const options = targetOptions([{ id: "t1", name: "Target" }], [{ id: "m1", label: "60/40" }]);
    expect(options.map(o => o.key)).toEqual(["categories:t1", "instruments:m1"]);
    expect(targetKey({ target_model_id: "t1", model_portfolio_id: null })).toBe("categories:t1");
    expect(targetKey({ model_portfolio_id: "m1" })).toBe("instruments:m1");
    expect(targetKey({})).toBe("");
  });
  it("saves one column and clears the other", () => {
    expect(targetSelection("categories:t1")).toEqual({ target_model_id: "t1", model_portfolio_id: null });
    expect(targetSelection("instruments:m1")).toEqual({ target_model_id: null, model_portfolio_id: "m1" });
    expect(targetSelection("")).toEqual({ target_model_id: null, model_portfolio_id: null });
  });
});
