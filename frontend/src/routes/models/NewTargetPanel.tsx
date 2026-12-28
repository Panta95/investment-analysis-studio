import { FormEvent, useEffect, useState } from "react";

import { listPortfolios } from "../../api/portfolios";
import { getTargetProposal, listTargetModels } from "../../api/targetModels";
import SegmentedControl from "../../components/SegmentedControl";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { errorMessage, formatCurrency, formatPercent } from "../../lib/format";
import type { PortfolioSummary } from "../../types/portfolio";
import type { TargetMeasure, TargetModel, TargetProposal } from "../../types/targetModels";
import CategoryBar from "./CategoryBar";
import { categoryColor, categoryLabel } from "./model";
import type { TargetStart } from "./useTargetDraft";

/**
 * Nuovo obiettivo nel pannello laterale: nome, descrizione, misura e da dove
 * partire (categorie vuote, una copia di un altro obiettivo, le posizioni di
 * oggi di un portafoglio). Non crea nulla: apre la pagina dell'obiettivo con la
 * bozza, dove si scrivono pesi e bande e lo si crea dalla barra in basso.
 */
export default function NewTargetPanel({ link, onClose, onStart }: {
  /** Dalla Pianificazione: il portafoglio da cui si parte e a cui collegarlo. */
  link?: { id: string; name: string };
  onClose: () => void;
  onStart: (start: TargetStart) => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [measure, setMeasure] = useState<TargetMeasure>("capital");
  const [source, setSource] = useState(link ? `positions:${link.id}` : "empty");
  const [linked, setLinked] = useState(Boolean(link));
  const [targets, setTargets] = useState<TargetModel[]>([]);
  const [portfolios, setPortfolios] = useState<PortfolioSummary[]>([]);
  const [proposal, setProposal] = useState<TargetProposal | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    void Promise.all([listTargetModels().catch(() => []), listPortfolios("real").then((response) => response.results).catch(() => [])])
      .then(([objectives, real]) => { setTargets(objectives); setPortfolios(real.filter((portfolio) => portfolio.position_count > 0)); });
  }, []);

  const [kind, id] = source.split(":");
  const copied = kind === "copy" ? targets.find((target) => target.id === id) ?? null : null;
  const from = kind === "positions" ? portfolios.find((portfolio) => portfolio.id === id) ?? (link?.id === id ? link : null) : null;
  // Il portafoglio da collegare: quello della Pianificazione o quello da cui si parte.
  const candidate = link ?? (from ? { id: from.id, name: from.name } : null);

  useEffect(() => {
    setProposal(null);
    setError("");
    if (kind !== "positions" || !id) return;
    let active = true;
    setLoading(true);
    getTargetProposal(id)
      .then((result) => { if (active) setProposal(result); })
      .catch((currentError) => { if (active) setError(errorMessage(currentError)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [source]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const common = { name: name.trim(), description: description.trim(), link: Boolean(candidate && linked), source: candidate ?? undefined };
    if (copied) {
      onStart({ ...common, measure: copied.measure ?? "capital", categories: copied.categories, leveraged: copied.leveraged,
        target_amount: copied.target_amount, names: copied.instrument_names, origin: `Copia di ${copied.name}` });
    } else if (proposal) {
      onStart({ ...common, measure: "capital", categories: proposal.categories, names: proposal.instrument_names,
        origin: `Dalle posizioni di ${proposal.portfolio_name} oggi` });
    } else {
      onStart({ ...common, measure });
    }
  }

  const parts = (proposal?.categories ?? []).filter((category) => category.weight_pct > 0)
    .map((category) => ({ key: category.category_id, label: categoryLabel(category.category_id), value: category.weight_pct, color: categoryColor(category.category_id) }));
  const ready = name.trim() && (kind !== "positions" || proposal) && (kind !== "copy" || copied);

  return <SidePanel title="Nuovo obiettivo" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} onChange={(event) => setName(event.target.value)} required maxLength={160} placeholder="Es. Crescita" />
      </label>
      <label className="field-stack compact-field">
        <span>Descrizione</span>
        <input value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} placeholder="Facoltativa" />
      </label>
      <label className="field-stack compact-field">
        <span>Parti da</span>
        <select value={source} onChange={(event) => setSource(event.target.value)}>
          <option value="empty">Categorie vuote</option>
          {targets.length ? <optgroup label="Una copia di">
            {targets.map((target) => <option key={target.id} value={`copy:${target.id}`}>{target.name}</option>)}
          </optgroup> : null}
          {portfolios.length || link ? <optgroup label="Le posizioni di oggi di">
            {link && !portfolios.some((portfolio) => portfolio.id === link.id) ? <option value={`positions:${link.id}`}>{link.name}</option> : null}
            {portfolios.map((portfolio) => <option key={portfolio.id} value={`positions:${portfolio.id}`}>{portfolio.name}</option>)}
          </optgroup> : null}
        </select>
      </label>
      {kind === "empty" ? <div className="field-stack compact-field">
        <span>Misura delle categorie</span>
        <SegmentedControl ariaLabel="Misura delle categorie" value={measure} onChange={(value) => setMeasure(value as TargetMeasure)}
          options={[{ value: "capital", label: "Capitale" }, { value: "exposure", label: "Esposizione" }]} />
        <small className="field-note">Esposizione serve con strumenti a leva: le categorie possono superare il 100 %</small>
      </div> : null}
      {copied ? <p className="small muted">Pesi, voci e bande di {copied.name}, misurati {copied.measure === "exposure" ? "sull'esposizione" : "sul capitale"}. L'originale non cambia.</p> : null}
      {kind === "positions" ? <div className="recap" aria-busy={loading}>
        {loading ? <p className="small muted" role="status">Leggo le posizioni…</p> : null}
        {proposal ? <>
          <p className="small">Categorie e voci partono dai pesi di oggi di <b>{proposal.portfolio_name}</b>, su{" "}
            <span className="figure">{formatCurrency(proposal.market_value)}</span> di posizioni valorizzate e classificate. Le bande le scegli tu.</p>
          <CategoryBar label={`Categorie di ${proposal.portfolio_name} oggi`} parts={parts} />
          <ul className="target-legend">
            {parts.map((part) => <li key={part.key}><i className="legend-dot" style={{ background: part.color }} />{part.label}
              <b className="figure">{formatPercent(part.value, 1)}</b></li>)}
          </ul>
          {proposal.excluded.length ? <p className="small warn-text">Restano fuori: {proposal.excluded.map((item) =>
            `${item.label} (${item.reason === "unvalued" ? "senza prezzo" : "da classificare"})`).join(", ")}.</p> : null}
        </> : null}
      </div> : null}
      {candidate ? <label className="check-line">
        <input type="checkbox" checked={linked} onChange={(event) => setLinked(event.target.checked)} />
        <span>Collegalo a {candidate.name} quando lo crei: lo useranno Posizioni e Pianificazione</span>
      </label> : null}
      <p className="small muted">Pesi, voci e bande si scrivono nella pagina dell'obiettivo, che si crea dalla barra in basso.
        {candidate ? "" : " Lo colleghi a un portafoglio dalla sua Pianificazione."}</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Continua" disabled={!ready} onCancel={onClose} />
    </form>
  </SidePanel>;
}
