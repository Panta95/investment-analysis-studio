import { FormEvent, useState } from "react";

import { createPortfolio } from "../../api/portfolios";
import SegmentedControl from "../../components/SegmentedControl";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage } from "../../lib/format";
import { REBALANCING_LABELS } from "../../lib/labels";
import type { ModelConstructionMode, PortfolioAllocationMode, PortfolioDetail, PortfolioRebalancing } from "../../types/portfolio";

/**
 * Nuovo portafoglio modello o nuovo benchmark personale, nel pannello laterale.
 * La costruzione (per strumenti o per categorie) non si cambia dopo: si sceglie
 * qui. Un benchmark è sempre a percentuali.
 */
export default function NewModelPanel({ kind, onClose, onCreated }: {
  kind: "portfolio" | "benchmark";
  onClose: () => void;
  onCreated: (model: PortfolioDetail) => void;
}) {
  const benchmark = kind === "benchmark";
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [construction, setConstruction] = useState<ModelConstructionMode>("instruments");
  const [weights, setWeights] = useState<PortfolioAllocationMode>("weight");
  const [rebalancing, setRebalancing] = useState<PortfolioRebalancing>(benchmark ? "monthly" : "yearly");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const byWeight = benchmark || construction === "categories" || weights === "weight";

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const created = await createPortfolio({
        name: name.trim(),
        description: description.trim() || null,
        kind,
        construction_mode: benchmark ? "instruments" : construction,
        allocation_mode: byWeight ? "weight" : "shares",
        rebalancing: byWeight ? rebalancing : "none",
        account_id: null,
        positions: [],
      });
      onCreated(created);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={benchmark ? "Nuovo benchmark personale" : "Nuovo portafoglio modello"} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} onChange={(event) => setName(event.target.value)} required maxLength={160}
          placeholder={benchmark ? "Es. 80/20 MSCI World e titoli di Stato" : "Es. 60/40 Globale"} />
      </label>
      <label className="field-stack compact-field">
        <span>Descrizione</span>
        <input value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} placeholder="Facoltativa" />
      </label>
      {!benchmark ? <>
        <div className="field-stack compact-field">
          <span>Costruzione</span>
          <SegmentedControl ariaLabel="Costruzione" value={construction} onChange={(value) => setConstruction(value as ModelConstructionMode)}
            options={[{ value: "instruments", label: "Per strumenti" }, { value: "categories", label: "Per categorie" }]} />
          <small className="field-note">{construction === "categories"
            ? "Pesi alle categorie, poi agli strumenti dentro ciascuna. Non si cambia dopo la creazione"
            : "Pesi o quote per ogni strumento. Non si cambia dopo la creazione"}</small>
        </div>
        {construction === "instruments" ? <div className="field-stack compact-field">
          <span>Pesi</span>
          <SegmentedControl ariaLabel="Pesi" value={weights} onChange={(value) => setWeights(value as PortfolioAllocationMode)}
            options={[{ value: "weight", label: "Percentuali" }, { value: "shares", label: "Quote" }]} />
          <small className="field-note">{weights === "shares"
            ? "Le quote possedute: il peso viene dal controvalore, senza ribilanciamento"
            : "Una percentuale per strumento, riportata a 100"}</small>
        </div> : null}
      </> : null}
      {byWeight ? <label className="field-stack compact-field">
        <span>Ribilanciamento nelle analisi</span>
        <select value={rebalancing} onChange={(event) => setRebalancing(event.target.value as PortfolioRebalancing)}>
          {(Object.keys(REBALANCING_LABELS) as PortfolioRebalancing[]).map((value) => <option key={value} value={value}>{REBALANCING_LABELS[value]}</option>)}
        </select>
      </label> : null}
      <p className="small muted">{benchmark
        ? "Sempre a percentuali, anche con indici al posto degli strumenti. Lo scegli come benchmark nell'Andamento di un portafoglio."
        : "Strumenti e pesi si scrivono nella pagina del modello."}</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <div className="panel-form-actions">
        <button className="button button-primary" type="submit" disabled={saving || !name.trim()}>
          {benchmark ? "Crea benchmark" : "Crea modello"}
        </button>
        <button className="button button-quiet" type="button" onClick={onClose}>Annulla</button>
      </div>
    </form>
  </SidePanel>;
}
