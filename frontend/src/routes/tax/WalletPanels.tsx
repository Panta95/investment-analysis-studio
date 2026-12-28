import { useEffect, useRef, useState, type FormEvent } from "react";

import { activateTax, previewActivation, saveTaxWallet } from "../../api/tax";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { errorMessage, formatCurrency, formatDate, plural } from "../../lib/format";
import type { PortfolioSummary } from "../../types/portfolio";
import type { ActivationInputs, TaxLedgerData, TaxWallet, TaxWorkspace } from "../../types/tax";
import type { AccountSummary } from "../../types/wealth";

/** I conti con portafogli reali: uno zainetto per conto, come presso la banca.
 *  I portafogli senza conto restano scelte a sé. */
interface WalletSource { key: string; label: string; accountId: string | null; portfolioIds: string[]; owner?: string }

export function walletSources(portfolios: PortfolioSummary[], accounts: AccountSummary[], wallets: TaxWallet[], current?: string): WalletSource[] {
  const owner = (ids: string[]) => wallets.find((wallet) => wallet.id !== current && wallet.portfolio_ids.some((id) => ids.includes(id)))?.name;
  const sources: WalletSource[] = [];
  for (const account of accounts) {
    const ids = portfolios.filter((item) => item.account_id === account.id).map((item) => item.id);
    if (ids.length) sources.push({ key: account.id, label: account.name, accountId: account.id, portfolioIds: ids, owner: owner(ids) });
  }
  for (const portfolio of portfolios.filter((item) => !item.account_id)) {
    sources.push({ key: `portfolio:${portfolio.id}`, label: `${portfolio.name} (senza conto)`, accountId: null, portfolioIds: [portfolio.id], owner: owner([portfolio.id]) });
  }
  return sources;
}

/** Nuovo zainetto: il nome e il conto; i portafogli seguono il conto. */
export function NewWalletPanel({ sources, preferred, onClose, onCreated }: {
  sources: WalletSource[];
  preferred?: string | null;
  onClose: () => void;
  onCreated: (wallet: TaxWallet) => void | Promise<void>;
}) {
  const free = sources.filter((source) => !source.owner);
  const [name, setName] = useState("");
  const [key, setKey] = useState(() => (preferred && free.find((source) => source.portfolioIds.includes(preferred))?.key) || free[0]?.key || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const chosen = sources.find((source) => source.key === key);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) { setError("Inserisci il nome dello zainetto."); return; }
    setSaving(true);
    setError("");
    try {
      const created = await saveTaxWallet({ name: name.trim(), portfolio_ids: chosen?.portfolioIds ?? [], snapshots: [], profiles: {}, adjustments: {}, confirmed_zero: false });
      await onCreated(created);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  return <SidePanel title="Nuovo zainetto" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <div className="form-grid">
        <label className="field-stack compact-field"><span>Nome</span>
          <input maxLength={160} placeholder="Ad esempio Fineco" value={name} onChange={(event) => setName(event.target.value)} /></label>
        <label className="field-stack compact-field"><span>Conto</span>
          <select value={key} onChange={(event) => setKey(event.target.value)}>
            {!sources.length ? <option value="">Nessun portafoglio reale</option> : null}
            {sources.map((source) => <option key={source.key} value={source.key} disabled={Boolean(source.owner)}>
              {source.label}{source.owner ? ` · ha già lo zainetto «${source.owner}»` : ""}
            </option>)}
          </select></label>
      </div>
      {chosen ? <p className="small muted">Comprende {plural(chosen.portfolioIds.length, "portafoglio", "portafogli")} del conto, e anche quelli che collegherai in seguito.</p> : null}
      <p className="small muted">Uno zainetto per conto, come presso la banca. Dopo la creazione inserisci la lettura delle minus dalla banca, oppure conferma che lo storico parte senza minus.</p>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <PanelFormActions submit="Crea zainetto" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

/**
 * Attiva gli addebiti automatici: il conto, la ricostruzione dall'origine,
 * l'anteprima degli addebiti e della variazione del conto prima di applicare.
 * L'anteprima si ricalcola da sola a ogni scelta.
 */
export function ActivationPanel({ workspace, accounts, onClose, onActivated }: {
  workspace: TaxWorkspace;
  accounts: AccountSummary[];
  onClose: () => void;
  onActivated: () => void | Promise<void>;
}) {
  const eurAccounts = accounts.filter((account) => account.currency === "EUR");
  const [inputs, setInputs] = useState<ActivationInputs>(() => ({
    account_id: workspace.ledger.account_id ?? (eurAccounts.length === 1 ? eurAccounts[0].id : ""),
    from_origin: workspace.wallet.snapshot_mode === "comparison",
    confirmed_zero: workspace.wallet.confirmed_zero,
  }));
  const [preview, setPreview] = useState<TaxLedgerData | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ticket = useRef(0);

  useEffect(() => {
    if (!inputs.account_id) { setPreview(null); return; }
    const current = ++ticket.current;
    setBusy(true);
    setError("");
    previewActivation(workspace.wallet.id, inputs)
      .then((result) => { if (current === ticket.current) setPreview(result); })
      .catch((currentError) => { if (current === ticket.current) { setPreview(null); setError(errorMessage(currentError)); } })
      .finally(() => { if (current === ticket.current) setBusy(false); });
  }, [workspace.wallet.id, inputs]);

  async function activate() {
    if (!preview) return;
    setBusy(true);
    setError("");
    try {
      await activateTax(workspace.wallet.id, inputs, preview.source_fingerprint);
      await onActivated();
    } catch (currentError) {
      setError(errorMessage(currentError));
      setBusy(false);
    }
  }

  const charges = preview?.settlements.filter((settlement) => !settlement.inline) ?? [];
  const blocked = !preview || preview.state.incomplete || !preview.cash_available;
  return <SidePanel title="Attiva gli addebiti automatici" onClose={onClose} wide
    footer={<>
      <button type="button" className="button button-primary" disabled={busy || blocked} onClick={() => void activate()}>Attiva gli addebiti</button>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
    </>}>
    <div className="panel-form">
      <p className="small muted">Usa le operazioni già registrate: aggiunge sul conto gli addebiti delle imposte mancanti, senza reinserire compravendite o movimenti scritti a mano. Da qui in poi importazioni e modifiche li ricalcolano.</p>
      <label className="field-stack compact-field"><span>Conto per gli addebiti</span>
        <select value={inputs.account_id} onChange={(event) => setInputs((old) => ({ ...old, account_id: event.target.value }))}>
          <option value="">Scegli un conto in EUR</option>
          {eurAccounts.map((account) => <option key={account.id} value={account.id}>{account.name}</option>)}
        </select></label>
      <label className="check-line"><input type="checkbox" checked={inputs.from_origin} onChange={(event) => setInputs((old) => ({ ...old, from_origin: event.target.checked }))} />
        Ricostruisci dall'origine; usa le letture della banca solo come confronto</label>
      <label className="check-line"><input type="checkbox" checked={inputs.confirmed_zero} onChange={(event) => setInputs((old) => ({ ...old, confirmed_zero: event.target.checked }))} />
        Lo storico parte senza minus pregresse</label>
      {busy && !preview ? <p className="small muted" role="status">Calcolo dell'anteprima…</p> : null}
      {preview ? <section aria-label="Anteprima attivazione" aria-busy={busy} className="tax-activation-preview">
        <dl className="recap">
          <div><dt>Variazione del saldo del conto</dt><dd className="figure">{formatCurrency(preview.summary.cash_change)}</dd></div>
          <div><dt>Minus residue</dt><dd className="figure">{formatCurrency(preview.state.balance)}</dd></div>
          <div><dt>Imposte calcolate</dt><dd className="figure">{formatCurrency(preview.summary.tax_calculated)}</dd></div>
        </dl>
        {preview.state.incomplete ? <p className="warn-text small">Ricostruzione incompleta: {preview.state.warnings[0] ?? "controlla profili e operazioni"}. Gli addebiti si attivano a calcolo completo.</p> : null}
        {!preview.cash_available ? <p className="warn-text small">Scegli un conto in EUR per gli addebiti.</p> : null}
        {preview.comparisons.map((item) => <p key={item.date} className="small">Lettura del {formatDate(item.date)}: {formatCurrency(item.bank_balance)} · ricostruito {formatCurrency(item.calculated_balance)} · scarto {formatCurrency(item.difference)}{item.incomplete ? " · parziale" : ""}</p>)}
        <h3 className="tax-subhead">Addebiti da registrare ({charges.length})</h3>
        {charges.length ? <ul className="tax-plain-list">{charges.map((settlement) => <li key={settlement.id}>
          <span className="figure">{formatDate(settlement.payment_date)}</span>
          <span>{settlement.kind === "diverse" ? "Capital gain" : "Redditi di capitale"}</span>
          <span className="figure">{formatCurrency(settlement.amount)}</span>
        </li>)}</ul> : <p className="small muted">Nessun addebito separato: le imposte sono già nelle operazioni o non ce ne sono.</p>}
      </section> : null}
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
    </div>
  </SidePanel>;
}
