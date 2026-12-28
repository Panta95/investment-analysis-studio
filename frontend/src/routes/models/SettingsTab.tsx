import DecimalField from "../../components/DecimalField";
import SegmentedControl from "../../components/SegmentedControl";
import { Card } from "../../components/ui/Layout";
import { REBALANCING_LABELS } from "../../lib/labels";
import type { PortfolioAllocationMode, PortfolioRebalancing } from "../../types/portfolio";
import { kindLabel } from "./model";
import type { ModelDraft } from "./useModelDraft";

/** Le conseguenze dell'eliminazione, dagli usi del modello. */
function deletionText(draft: ModelDraft): string {
  const usage = draft.usage;
  if (!usage) return "Il modello sparisce dall'elenco. Si annulla dalla Cronologia.";
  const parts: string[] = [];
  if (usage.analyses.length) parts.push(`${usage.analyses.length === 1 ? "un'analisi salvata, che perderà" : `${usage.analyses.length} analisi salvate, che perderanno`} questa serie`);
  if (usage.projects.length) parts.push(`${usage.projects.length === 1 ? "un progetto" : `${usage.projects.length} progetti`} del Laboratorio CMA, che ${usage.projects.length === 1 ? "conserva la sua" : "conservano la loro"} fotografia`);
  if (usage.benchmark_of.length) parts.push(`il benchmark di ${usage.benchmark_of.map((item) => item.name).join(", ")}`);
  if (usage.target_of.length) parts.push(`l'obiettivo di ${usage.target_of.map((item) => item.name).join(", ")}`);
  return parts.length ? `Lo usano ${parts.join(", ")}. Si annulla dalla Cronologia.` : "Non lo usa nessuna analisi né progetto. Si annulla dalla Cronologia.";
}

/**
 * Le impostazioni in card: nome e descrizione, tipo e costruzione in sola
 * lettura (si scelgono alla creazione); pesi, ribilanciamento e cifra target per
 * le analisi; in fondo l'eliminazione con le conseguenze. Le modifiche vanno
 * nella stessa bozza dell'allocazione.
 */
export default function SettingsTab({ draft, canDelete, onDelete }: { draft: ModelDraft; canDelete: boolean; onDelete: () => void }) {
  const portfolio = draft.portfolio!;
  const categories = portfolio.construction_mode === "categories";
  const benchmark = portfolio.kind === "benchmark";
  const byShares = !categories && !benchmark && draft.allocationMode === "shares";
  return <div className="settings-tab">
    <div className="grid-2">
      <Card title="Modello">
        <div className="panel-form">
          <label className="field-stack compact-field"><span>Nome</span>
            <input value={draft.name} maxLength={160} onChange={(event) => draft.setName(event.target.value)} /></label>
          <label className="field-stack compact-field"><span>Descrizione</span>
            <input value={draft.description} maxLength={2000} placeholder="Facoltativa" onChange={(event) => draft.setDescription(event.target.value)} /></label>
          <div className="form-row-2">
            <label className="field-stack compact-field"><span>Tipo</span><input value={kindLabel(portfolio)} readOnly /><small>Si sceglie alla creazione</small></label>
            <label className="field-stack compact-field"><span>Costruzione</span><input value={categories ? "Per categorie" : "Per strumenti"} readOnly /><small>Si sceglie alla creazione</small></label>
          </div>
        </div>
      </Card>
      <Card title="Nelle analisi">
        <div className="panel-form">
          {!categories && !benchmark ? <div className="field-stack compact-field"><span>Pesi</span>
            <SegmentedControl ariaLabel="Pesi" value={draft.allocationMode} onChange={(value) => draft.setAllocationMode(value as PortfolioAllocationMode)}
              options={[{ value: "weight", label: "Percentuali sul totale" }, { value: "shares", label: "Quote" }]} />
            <small>A quote i pesi seguono i prezzi e il ribilanciamento non serve</small></div> : null}
          <div className="form-row-2">
            {!byShares ? <label className="field-stack compact-field"><span>Ribilanciamento</span>
              <select value={draft.rebalancing} onChange={(event) => draft.setRebalancing(event.target.value as PortfolioRebalancing)}>
                {(Object.keys(REBALANCING_LABELS) as PortfolioRebalancing[]).map((value) => <option key={value} value={value}>{REBALANCING_LABELS[value]}</option>)}
              </select><small>Come si riallineano i pesi nella serie dell'Analisi</small></label> : null}
            {!byShares ? <DecimalField label="Cifra target (€)" name="target-amount" value={draft.targetAmount} onChange={draft.setTargetAmount}
              hint="Facoltativa: mostra il controvalore di ogni voce" /> : null}
          </div>
        </div>
      </Card>
    </div>
    {canDelete ? <section className="card danger-zone">
      <div>
        <h2>Elimina modello</h2>
        <p className="small muted">{deletionText(draft)}</p>
      </div>
      <button type="button" className="button button-danger" onClick={onDelete}>Elimina modello</button>
    </section> : null}
  </div>;
}
