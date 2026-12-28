import Icon from "../../components/ui/Icon";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import { formatNumber } from "../../lib/format";
import { newConstructionId } from "../../lib/construction";
import type { CmaEdition, CmaScenario } from "../../types/construction";
import { investable, MAX_SCENARIOS } from "./model";
import NumberInput from "./NumberInput";

const text = (value: number, decimals = 1) => formatNumber(value, value % 1 ? decimals : 0);

/** Che cosa fa lo scenario, in una frase: si legge senza aprire i campi. */
function describe(scenario: CmaScenario, inflation: number): string {
  if (scenario.original) return "Le ipotesi dell'edizione, senza modifiche. Si duplica per esplorarne altre.";
  const parts: string[] = [];
  if (scenario.equity_delta_pp) parts.push(`${scenario.equity_delta_pp > 0 ? "aggiunge" : "toglie"} ${text(Math.abs(scenario.equity_delta_pp))} punti al rendimento atteso delle azioni`);
  if (scenario.correlation_blend) parts.push(`avvicina ogni correlazione a +1 per il ${text(scenario.correlation_blend * 100, 0)} % della distanza: la diversificazione rende meno`);
  if (scenario.inflation_pct != null && Math.abs(scenario.inflation_pct - inflation) > 1e-9) parts.push(`usa un'inflazione del ${text(scenario.inflation_pct)} % invece del ${text(inflation)} %`);
  const overrides = new Set([...Object.keys(scenario.return_overrides), ...Object.keys(scenario.volatility_overrides)]).size;
  if (overrides) parts.push(`riscrive rendimento o volatilità di ${overrides === 1 ? "una classe" : `${overrides} classi`}`);
  if (!parts.length) return "Per ora uguale all'originale: cambia un valore per esplorare un'altra ipotesi.";
  const sentence = parts.join("; ");
  return `${sentence[0].toUpperCase()}${sentence.slice(1)}.`;
}

/**
 * Scenari in card: variazione delle azioni, aumento delle correlazioni,
 * inflazione; rendimenti e volatilità per classe in un pannello apribile.
 * L'originale è in sola lettura.
 */
export default function ScenariosTab({ scenarios, edition, busy, onChange }: {
  scenarios: CmaScenario[];
  edition: CmaEdition;
  busy: boolean;
  onChange: (next: CmaScenario[]) => void;
}) {
  const assets = investable(edition);
  const inflation = edition.assets.find((asset) => asset.group === "inflation")?.compound_pct ?? 0;
  const original = scenarios.find((scenario) => scenario.original) ?? scenarios[0];
  const canAdd = scenarios.length < MAX_SCENARIOS;
  function update(index: number, patch: Partial<CmaScenario>) { onChange(scenarios.map((scenario, at) => at === index ? { ...scenario, ...patch } : scenario)); }
  function copy(scenario: CmaScenario, name: string) {
    onChange([...scenarios, { ...structuredClone(scenario), id: newConstructionId(), name, original: false }]);
  }
  function override(index: number, field: "return_overrides" | "volatility_overrides", assetId: string, value: number | null) {
    const values = { ...scenarios[index][field] };
    if (value == null) delete values[assetId]; else values[assetId] = value;
    update(index, { [field]: values });
  }

  return <>
    <div className="lab-scens">
      {scenarios.map((scenario, index) => <section className="card lab-scen" key={scenario.id} aria-label={`Scenario ${scenario.name}`}>
        <div className="card-head">
          <h2>{scenario.name}</h2>
          <div className="card-aside">{scenario.original ? <Pill plain>originale</Pill>
            : <MoreMenu label={`Azioni · ${scenario.name}`} items={[
              { label: "Duplica", icon: "plus", disabled: !canAdd, hint: canAdd ? undefined : "al massimo cinque", onSelect: () => copy(scenario, `${scenario.name} · variante`) },
              { label: "Rimuovi scenario", icon: "x", danger: true, separated: true, onSelect: () => onChange(scenarios.filter((_, at) => at !== index)) },
            ]} />}</div>
        </div>
        <fieldset disabled={busy} className="lab-plain-fieldset lab-scen-body">
          {scenario.original ? null : <label className="field-stack">Nome dello scenario
            <input value={scenario.name} maxLength={160} onChange={(event) => update(index, { name: event.target.value })} /></label>}
          <div className="grid-3">
            <label className="field-stack">Azioni (± punti)
              {scenario.original ? <input className="figure" readOnly value="0" />
                : <NumberInput className="figure" value={scenario.equity_delta_pp} onValue={(value) => update(index, { equity_delta_pp: value ?? 0 })} />}</label>
            <label className="field-stack">Correlazioni (+ %)
              {scenario.original ? <input className="figure" readOnly value="0" />
                : <NumberInput className="figure" value={Math.round(scenario.correlation_blend * 100)} onValue={(value) => update(index, { correlation_blend: Math.min(100, Math.max(0, value ?? 0)) / 100 })} />}</label>
            <label className="field-stack">Inflazione (%)
              {scenario.original ? <input className="figure" readOnly value={text(inflation)} />
                : <NumberInput className="figure" value={scenario.inflation_pct} placeholder={text(inflation)} onValue={(value) => update(index, { inflation_pct: value })} />}</label>
          </div>
          <p className="small muted">{describe(scenario, inflation)}</p>
          <details className="fold">
            <summary>Rendimenti e volatilità per classe</summary>
            <div className="fold-body">
              <table className="data-table data-table-compact">
                <thead><tr><th>Classe</th><th className="num">Rendimento</th><th className="num">Volatilità</th></tr></thead>
                <tbody>{assets.map((asset) => {
                  const base = asset.arithmetic_pct + (asset.group === "equity" ? scenario.equity_delta_pp : 0);
                  return <tr key={asset.id}><td>{asset.name}</td>
                    {scenario.original ? <>
                      <td className="num figure">{text(asset.arithmetic_pct, 2)} %</td><td className="num figure">{text(asset.volatility_pct, 2)} %</td>
                    </> : <>
                      <td className="num inputs"><NumberInput aria-label={`Rendimento ${asset.name} (%)`} value={scenario.return_overrides[asset.id]} placeholder={text(base, 2)}
                        onValue={(value) => override(index, "return_overrides", asset.id, value)} /></td>
                      <td className="num inputs"><NumberInput aria-label={`Volatilità ${asset.name} (%)`} value={scenario.volatility_overrides[asset.id]} placeholder={text(asset.volatility_pct, 2)}
                        onValue={(value) => override(index, "volatility_overrides", asset.id, value)} /></td>
                    </>}</tr>;
                })}</tbody>
              </table>
              <p className="note">{scenario.original ? "Rendimenti aritmetici e volatilità dell'edizione, in euro, prima dei costi." : "Vuoto: l'ipotesi dell'edizione. Un valore scritto sostituisce anche la variazione delle azioni."}</p>
            </div>
          </details>
        </fieldset>
      </section>)}
      {canAdd ? <button type="button" className="new-card" disabled={busy} onClick={() => copy(original, `Scenario ${scenarios.length + 1}`)}>
        <Icon name="plus" size={20} /><span>Nuovo scenario</span><span className="small">Una copia dell'originale da modificare</span>
      </button> : null}
    </div>
    <p className="note">Gli scenari sono sensibilità dell'app sulle ipotesi della fonte: non hanno una probabilità e non sono previsioni del gestore.</p>
  </>;
}
