import { describe, expect, it } from "vitest";
import { toCsv } from "../lib/downloads";
import { metricsToCsv } from "../routes/analysis/model";

describe("toCsv", () => {
  it("quotes every cell and doubles the quotes inside", () => {
    expect(toCsv([["a", 'b "c"'], [1, null]])).toBe('"a","b ""c"""\r\n"1",""');
  });

  it("neutralizes text a spreadsheet would run, but not numbers", () => {
    const csv = toCsv([["=SUM(A1)", "+1", "-x", "@cmd", -12.5]], { separator: ";" });
    expect(csv).toBe(`"'=SUM(A1)";"'+1";"'-x";"'@cmd";"-12.5"`);
  });

  it("starts with the BOM only when asked", () => {
    expect(toCsv([["x"]], { bom: true })).toBe('﻿"x"');
  });

  it("protects the analysis metrics export too", () => {
    expect(metricsToCsv([{ nome: "=HYPERLINK()", rendimento: -0.1 }])).toBe(
      `"nome","rendimento"\r\n"'=HYPERLINK()","-0.1"`
    );
  });
});
