import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";

import { createPortfolioGroup, getWealthOverview, updatePortfolioGroup } from "../../api/wealth";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage, formatCurrency, plural } from "../../lib/format";
import type { PortfolioGroup, WealthPortfolioItem } from "../../types/wealth";
import { useAsyncResource } from "../../hooks/useAsyncResource";

/**
 * Nuovo gruppo e modifica nel pannello laterale: nome, descrizione e i
 * portafogli raggruppati per conto con il loro valore. Un portafoglio può stare
 * in più gruppi, quindi nessuno è escluso perché già usato altrove.
 */
export default function GroupEditor({ group, onClose, onSaved }: {
  /** null per un gruppo nuovo. */
  group: PortfolioGroup | null;
  onClose: () => void;
  onSaved: (group: PortfolioGroup) => void | Promise<void>;
}) {
  const [name, setName] = useState(group?.name ?? "");
  const [description, setDescription] = useState(group?.description ?? "");
  const [selected, setSelected] = useState<string[]>(group?.member_ids ?? []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const overview = useAsyncResource(() => getWealthOverview(false, true, false), []);
  const portfolios = overview.data?.portfolios ?? null;

  const byAccount = new Map<string, { name: string; items: WealthPortfolioItem[] }>();
  (portfolios ?? []).forEach((portfolio) => {
    const key = portfolio.account_id ?? "";
    const entry = byAccount.get(key) ?? { name: portfolio.account_name ?? "Senza conto", items: [] };
    entry.items.push(portfolio);
    byAccount.set(key, entry);
  });
  const chosen = (portfolios ?? []).filter((portfolio) => selected.includes(portfolio.portfolio_id));
  const accounts = new Set(chosen.map((portfolio) => portfolio.account_id ?? "")).size;
  const value = chosen.some((portfolio) => portfolio.market_value == null)
    ? null
    : chosen.reduce((sum, portfolio) => sum + (portfolio.market_value ?? 0), 0);

  function toggle(portfolioId: string) {
    setSelected((current) => current.includes(portfolioId)
      ? current.filter((id) => id !== portfolioId)
      : [...current, portfolioId]);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const payload = { name: name.trim(), description: description.trim() || null, portfolio_ids: selected };
      const saved = group ? await updatePortfolioGroup(group.id, payload) : await createPortfolioGroup(payload);
      await onSaved(saved);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  return <SidePanel title={group ? "Modifica gruppo" : "Nuovo gruppo"} onClose={onClose} focusField>
    <form className="panel-form" id="group-editor" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} onChange={(event) => setName(event.target.value)} placeholder="Es. Lungo termine" required maxLength={120} />
      </label>
      <label className="field-stack compact-field">
        <span>Descrizione</span>
        <input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Facoltativa" maxLength={500} />
      </label>
      <div className="field-stack compact-field">
        <span>Portafogli del gruppo</span>
        {portfolios == null ? <p className="muted">Caricamento dei portafogli…</p>
          : portfolios.length ? <div className="pick-list">
            {[...byAccount.entries()].map(([key, entry]) => <div key={key || "none"} role="group" aria-label={entry.name}>
              <span className="pick-list-head">{entry.name}</span>
              {entry.items.map((portfolio) => <label key={portfolio.portfolio_id}>
                <input type="checkbox" checked={selected.includes(portfolio.portfolio_id)} onChange={() => toggle(portfolio.portfolio_id)} />
                <span>{portfolio.name}</span>
                <span className="figure">{formatCurrency(portfolio.market_value)}</span>
              </label>)}
            </div>)}
          </div>
          : <p className="muted">Nessun portafoglio reale. Creane uno dalla pagina <Link to="/portfolios">Portafogli</Link>.</p>}
      </div>
      <div className="recap">
        <div>
          <span className="muted">{chosen.length
            ? `${plural(chosen.length, "portafoglio", "portafogli")} su ${plural(accounts, "conto", "conti")}`
            : "Nessun portafoglio scelto"}</span>
          <b className="figure">{chosen.length ? formatCurrency(value) : "—"}</b>
        </div>
      </div>
      {error || overview.error ? <div className="error-banner">{error || overview.error}</div> : null}
      <div className="panel-form-actions">
        <button className="button button-primary" type="submit" disabled={saving || !name.trim() || !selected.length}>
          {group ? "Salva gruppo" : "Crea gruppo"}
        </button>
        <button className="button button-quiet" type="button" onClick={onClose}>Annulla</button>
      </div>
    </form>
  </SidePanel>;
}
