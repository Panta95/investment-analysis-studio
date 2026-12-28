import { FormEvent, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { listAccounts } from "../../api/accounts";
import { createPortfolio, listPortfolios, updatePortfolio } from "../../api/portfolios";
import { listTargetModels } from "../../api/targetModels";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { GuideHelp } from "../../guide/GuideHelp";
import { errorMessage, formatCurrency } from "../../lib/format";
import { targetOptions, targetSelection, type TargetOption } from "../../lib/targetOptions";
import type { AccountSummary } from "../../types/wealth";

type Start = "history" | "today";

/**
 * Nuovo portafoglio reale nel pannello laterale: nome, conto in euro per la
 * liquidità, descrizione, obiettivo facoltativo e da dove si parte. Creato, si
 * apre il portafoglio sulle Operazioni: con lo storico per importarlo o
 * scriverlo, con la situazione di oggi direttamente sul modulo dei
 * trasferimenti in ingresso (le posizioni alla data con il loro carico).
 */
export default function NewPortfolioPanel({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const [accounts, setAccounts] = useState<AccountSummary[] | null>(null);
  const [accountsError, setAccountsError] = useState("");
  const [targets, setTargets] = useState<TargetOption[]>([]);
  const [name, setName] = useState("");
  const [accountId, setAccountId] = useState("");
  const [description, setDescription] = useState("");
  const [target, setTarget] = useState("");
  const [start, setStart] = useState<Start>("history");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function loadAccounts() {
    setAccountsError("");
    try {
      setAccounts((await listAccounts()).results);
    } catch (currentError) {
      setAccountsError(errorMessage(currentError));
    }
  }

  useEffect(() => {
    void loadAccounts();
    // Senza obiettivi si crea lo stesso: la scelta resta "Nessuno per ora".
    Promise.all([listTargetModels(), listPortfolios()]).then(([models, portfolios]) => setTargets(targetOptions(models,
      portfolios.results.filter((item) => item.kind !== "real" && item.allocation_mode === "weight" && item.position_count > 0)
        .map((item) => ({ id: item.id, label: item.name })))), () => undefined);
  }, []);

  const euro = (accounts ?? []).filter((account) => (account.currency ?? "EUR") === "EUR");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) { setError("Inserisci un nome per il portafoglio."); return; }
    if (!accountId) { setError("Un portafoglio reale va collegato a un conto per la liquidità."); return; }
    setSaving(true);
    setError("");
    try {
      const created = await createPortfolio({
        name: name.trim(), description: description.trim() || null, kind: "real",
        allocation_mode: "shares", account_id: accountId, positions: [],
      });
      // L'obiettivo non fa parte della creazione: si assegna subito dopo, come
      // dalla Pianificazione. Se non riesce il portafoglio c'è comunque.
      if (target) await updatePortfolio(created.id, targetSelection(target)).catch(() => undefined);
      navigate(`/portfolios/real/${created.id}?tab=transactions${start === "today" ? "&new=1&type=transfer_in" : ""}`);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  const groups: [string, TargetOption[]][] = [
    ["Obiettivi", targets.filter((option) => option.kind === "categories")],
    ["Modelli a pesi", targets.filter((option) => option.kind === "instruments")],
  ];

  return <SidePanel title="Nuovo portafoglio" onClose={onClose} focusField>
    <form className="panel-form" id="create-portafoglio" onSubmit={submit}>
      <p className="small muted">Un portafoglio reale si muove con le operazioni e usa la liquidità di un conto. <GuideHelp topic="creare-portafoglio" /></p>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} onChange={(event) => setName(event.target.value)} maxLength={160} placeholder="Es. PAC lungo termine" />
      </label>
      {accountsError ? <div className="error-banner" role="alert">
        Impossibile caricare i conti: {accountsError}{" "}
        <button className="button button-small" type="button" onClick={() => void loadAccounts()}>Riprova caricamento conti</button>
      </div> : null}
      {accounts && !euro.length ? <p className="small muted">Per creare un portafoglio serve un conto in euro per la liquidità. <Link to="/accounts?create=1">Crea conto</Link></p> : null}
      <label className="field-stack compact-field">
        <span>Conto per la liquidità</span>
        <select value={accountId} onChange={(event) => setAccountId(event.target.value)}>
          <option value="">Scegli il conto…</option>
          {euro.map((account) => <option key={account.id} value={account.id}>{account.name} · {formatCurrency(account.balance)}</option>)}
        </select>
        <small className="field-note">Solo conti in euro: le operazioni addebitano il conto</small>
      </label>
      <label className="field-stack compact-field">
        <span>Descrizione</span>
        <input value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} placeholder="Facoltativa" />
      </label>
      <label className="field-stack compact-field">
        <span>Obiettivo</span>
        <select value={target} onChange={(event) => setTarget(event.target.value)}>
          <option value="">Nessuno per ora</option>
          {groups.filter(([, options]) => options.length).map(([label, options]) => <optgroup key={label} label={label}>
            {options.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
          </optgroup>)}
        </select>
        <small className="field-note">Si può assegnare anche dopo, in Pianificazione</small>
      </label>
      <fieldset className="start-choice">
        <legend>Da dove parti?</legend>
        <label>
          <input type="radio" name="start" checked={start === "history"} onChange={() => setStart("history")} />
          <b>Ho le operazioni passate</b>
          <small>Dopo la creazione si apre il registro: importa i documenti Fineco o Directa, oppure inserisci le operazioni a mano</small>
        </label>
        <label>
          <input type="radio" name="start" checked={start === "today"} onChange={() => setStart("today")} />
          <b>Parto da quello che possiedo oggi</b>
          <small>Inserisci le posizioni alla data come trasferimenti in ingresso, con il prezzo di carico: lo storico precedente non serve</small>
        </label>
      </fieldset>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Crea portafoglio" disabled={saving || !euro.length} onCancel={onClose} />
    </form>
  </SidePanel>;
}
