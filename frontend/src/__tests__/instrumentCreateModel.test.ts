import { describe, expect, it, vi } from "vitest";
import type { InstrumentCardDraft } from "../types/instrument";

// model.ts importa il client http, che legge window al caricamento.
vi.hoisted(() => vi.stubGlobal("window", {}));

const { draftToForm, EMPTY_FORM, formToCreatePayload, formToManualFields } = await import(
  "../routes/instrument-create/model"
);

describe("creazione di una scheda", () => {
  it("mostra il TER in percento e lo salva in frazione, come la scheda", () => {
    const draft = {
      primary_identifier: "IE00B4L5Y983",
      primary_identifier_type: "isin",
      expense_ratio: 0.002,
    } as InstrumentCardDraft;
    const form = { ...EMPTY_FORM, ...draftToForm(draft, EMPTY_FORM) };
    expect(form.expense_ratio).toBe("0.2");
    expect(formToCreatePayload(form).expense_ratio).toBe(0.002);
    expect(formToManualFields(form).expense_ratio).toBe(0.002);
  });
});
