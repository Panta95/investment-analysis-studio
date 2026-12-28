import type { TargetModel } from "../types/targetModels";

/** Un modello che un portafoglio reale puo' inseguire: un obiettivo o un
 *  modello a strumenti. La chiave ("categories:<id>", "instruments:<id>") li tiene
 *  distinti, perche' vivono in due colonne alternative del portafoglio. */
export interface TargetOption {
  key: string;
  label: string;
  kind: "categories" | "instruments";
}

export function targetOptions(
  targets: Pick<TargetModel, "id" | "name">[],
  models: { id: string; label: string }[]
): TargetOption[] {
  return [
    ...targets.map((m) => ({ key: `categories:${m.id}`, label: m.name, kind: "categories" as const })),
    ...models.map((m) => ({ key: `instruments:${m.id}`, label: m.label, kind: "instruments" as const }))
  ];
}

export function targetKey(portfolio: { target_model_id?: string | null; model_portfolio_id?: string | null }): string {
  if (portfolio.target_model_id) return `categories:${portfolio.target_model_id}`;
  if (portfolio.model_portfolio_id) return `instruments:${portfolio.model_portfolio_id}`;
  return "";
}

/** Le due colonne da salvare: scegliere l'una azzera l'altra, "" le azzera entrambe. */
export function targetSelection(key: string) {
  const [kind, id] = key.split(":");
  return {
    target_model_id: kind === "categories" && id ? id : null,
    model_portfolio_id: kind === "instruments" && id ? id : null
  };
}
