import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";

import { listAccounts } from "../api/accounts";
import { listPortfolios } from "../api/portfolios";
import { deleteTaxWallet, getTaxWorkspace, listTaxScenarios, listTaxWallets, saveTaxWallet } from "../api/tax";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import Icon from "../components/ui/Icon";
import { MeasureStrip, PageHead } from "../components/ui/Layout";
import { Pill } from "../components/ui/Pill";
import WarnStrip from "../components/ui/WarnStrip";
import { usePopover } from "../components/ui/usePopover";
import ViewTabs from "../components/ui/ViewTabs";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistory, useHistoryVersion } from "../history/HistoryProvider";
import { errorMessage, formatCurrency, formatDate, plural } from "../lib/format";
import { taxToday } from "../lib/tax";
import type { PortfolioSummary } from "../types/portfolio";
import type { TaxScenario, TaxWallet, TaxWorkspace } from "../types/tax";
import type { AccountSummary } from "../types/wealth";
import SituationTab from "./tax/SituationTab";
import RegisterTab from "./tax/RegisterTab";
import SettlementsTab from "./tax/SettlementsTab";
import SimulatorTab from "./tax/SimulatorTab";
import WalletTab, { type WalletRequest } from "./tax/WalletTab";
import { ActivationPanel, NewWalletPanel, walletSources } from "./tax/WalletPanels";
import { lastReading, registerRows, TAX_TABS, yearOf, type TaxTab } from "./tax/model";
import "../styles/tax.css";

type Panel = "new-wallet" | "activate" | "reading" | null;

/**
 * La Fiscalità di uno zainetto: la testata con lo zainetto come titolo (e gli
 * altri nel suo menu), lo stato degli addebiti e la data, poi cinque schede.
 * La sintesi sta solo in Situazione; le altre schede hanno la fascia.
 */
export default function TaxPage() {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const [wallets, setWallets] = useState<TaxWallet[]>([]);
  const [portfolios, setPortfolios] = useState<PortfolioSummary[]>([]);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [workspace, setWorkspace] = useState<TaxWorkspace | null>(null);
  const [scenarios, setScenarios] = useState<TaxScenario[]>([]);
  const [asOf, setAsOf] = useState(taxToday());
  const [panel, setPanel] = useState<Panel>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [ready, setReady] = useState(false);
  const [loading, setLoading] = useState(false);
  const [editorKey, setEditorKey] = useState(0);
  // Una lettura nuova o la rettifica di un'operazione, chieste da Situazione e
  // Registro: le apre lo Zainetto.
  const [walletRequest, setWalletRequest] = useState<WalletRequest | null>(null);
  const requestHandled = useCallback(() => setWalletRequest(null), []);
  const { canDelete } = useAuth();
  const confirm = useConfirm();

  const historyVersion = useHistoryVersion();
  const { dirty } = useHistory();
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const lastSelection = useRef("");
  const generation = useRef(0);

  const requestedWallet = params.get("wallet");
  const selected = wallets.some((wallet) => wallet.id === requestedWallet) ? requestedWallet! : pickWallet(wallets, params.get("portfolio"));
  const requestedTab = params.get("tab") as TaxTab | null;
  const tab: TaxTab = location.hash.startsWith("#settlement-") ? "taxes" : requestedTab && TAX_TABS.some((item) => item.value === requestedTab) ? requestedTab : "situation";

  function update(values: Record<string, string | null>, hash?: string) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value); else next.delete(key);
    }
    setParams(next, { replace: false });
    if (hash !== undefined) window.history.replaceState(window.history.state, "", `${window.location.pathname}?${next.toString()}${hash}`);
  }
  const setTab = (next: TaxTab, hash?: string) => update({ tab: next === "situation" ? null : next }, hash ?? "");
  const chooseWallet = (id: string) => { setMessage(""); update({ wallet: id, portfolio: null }); };

  const loadLists = useCallback(async () => {
    const [items, portfolioList, accountList] = await Promise.all([listTaxWallets(), listPortfolios("real"), listAccounts()]);
    setWallets(items);
    setPortfolios(portfolioList.results);
    setAccounts(accountList.results);
    return items;
  }, []);

  useEffect(() => {
    loadLists().catch((currentError) => setError(errorMessage(currentError))).finally(() => setReady(true));
  }, [loadLists]);

  useEffect(() => {
    const selectionKey = `${selected}:${asOf}`;
    // Con una bozza aperta (zainetto, scenario) la Cronologia non la sovrascrive.
    if (lastSelection.current === selectionKey && dirtyRef.current) return;
    const changedSelection = lastSelection.current !== selectionKey;
    lastSelection.current = selectionKey;
    const ticket = ++generation.current;
    if (!selected) { setWorkspace(null); return; }
    setLoading(true);
    if (changedSelection) setWorkspace(null);
    setError("");
    Promise.all([getTaxWorkspace(selected, asOf), listTaxScenarios(selected)]).then(([data, saved]) => {
      if (generation.current !== ticket) return;
      setWorkspace(data);
      setScenarios(saved);
      setLoading(false);
    }).catch((currentError) => {
      if (generation.current === ticket) { setError(errorMessage(currentError)); setLoading(false); }
    });
  }, [selected, asOf, historyVersion]);

  const refresh = useCallback(async () => {
    if (!selected) return;
    const ticket = ++generation.current;
    const [data, saved] = await Promise.all([getTaxWorkspace(selected, asOf), listTaxScenarios(selected), loadLists()]);
    if (generation.current !== ticket) return;
    setWorkspace(data);
    setScenarios(saved);
    setEditorKey((key) => key + 1);
  }, [selected, asOf, loadLists]);

  async function removeWallet() {
    if (!workspace) return;
    const message = workspace.wallet.automatic
      ? "Eliminare letture, rettifiche e scenari di questo zainetto? Gli addebiti automatici delle imposte escono dal conto; i movimenti inseriti a mano e le operazioni restano. Si annulla dalla Cronologia, tranne gli scenari."
      : "Eliminare letture, rettifiche e scenari di questo zainetto? Le operazioni restano. Si annulla dalla Cronologia, tranne gli scenari.";
    if (!await confirm({ title: "Elimina zainetto", message, danger: true })) return;
    try {
      await deleteTaxWallet(workspace.wallet);
      const items = await loadLists();
      update({ wallet: items[0]?.id ?? null, portfolio: null, tab: null });
      setMessage(`Zainetto «${workspace.wallet.name}» eliminato.`);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  const sources = walletSources(portfolios, accounts, wallets, selected);
  const newWalletPanel = panel === "new-wallet" ? <NewWalletPanel sources={sources} preferred={params.get("portfolio")}
    onClose={() => setPanel(null)}
    onCreated={async (created) => {
      setPanel(null);
      await loadLists();
      update({ wallet: created.id, portfolio: null, tab: "wallet" });
      setMessage(`Zainetto «${created.name}» creato: inserisci la lettura delle minus dalla banca.`);
    }} /> : null;

  if (!ready) return <main className="workspace-page"><PageSkeleton tiles={4} chart rows={6} /></main>;

  if (!wallets.length) {
    return <main className="workspace-page tax-page">
      <section className="page-section">
        <div className="page-band full-bleed"><PageHead eyebrow="Patrimonio" title="Fiscalità" actions={<GuideHelp topic="fiscalita" />} /></div>
        {error ? <div className="error-banner" role="alert">{error}</div> : null}
        <section className="card empty-state tax-empty">
          <h2>Nessuno zainetto fiscale</h2>
          <p>Lo zainetto raccoglie plus, minus e imposte di un conto, come presso la banca: crealo per il conto dei tuoi portafogli, poi inserisci la lettura delle minus dalla banca.</p>
          <button type="button" className="button button-primary" disabled={!sources.length} onClick={() => setPanel("new-wallet")}><Icon name="plus" />Nuovo zainetto</button>
          {!sources.length ? <p className="small muted">Prima crea un portafoglio reale collegato a un conto.</p> : null}
        </section>
        {newWalletPanel}
      </section>
    </main>;
  }

  const wallet = wallets.find((item) => item.id === selected)!;
  return <main className="workspace-page tax-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead
          eyebrow="Zainetto fiscale"
          title={<WalletPicker wallets={wallets} current={wallet} accounts={accounts} portfolios={portfolios}
            onChoose={chooseWallet} onNew={() => setPanel("new-wallet")} />}
          meta={workspace ? <HeadMeta workspace={workspace} accounts={accounts} portfolios={portfolios} /> : null}
          actions={<>
            {workspace ? <Pill tone={workspace.wallet.automatic ? "measured" : "neutral"}>{workspace.wallet.automatic ? "Addebiti automatici attivi" : "Addebiti non ancora attivi"}</Pill> : null}
            <label className="tax-date-field">Alla data
              <input type="date" value={asOf} max="2100-12-31" onChange={(event) => { if (event.target.value) setAsOf(event.target.value); }} />
            </label>
            <GuideHelp topic="fiscalita" />
          </>}
        />
        <ViewTabs label="Viste della fiscalità" tabs={TAX_TABS} active={tab} onChoose={setTab}
          after={(value) => <TaxTabCount tab={value} workspace={workspace} />} />
      </div>

      {error ? <div className="error-banner" role="alert">{error}
        <button type="button" className="button button-small" onClick={() => void refresh().catch((currentError) => setError(errorMessage(currentError)))}>Rileggi dati</button>
      </div> : null}
      {message ? <div className="status-banner" role="status">{message}</div> : null}
      {!workspace ? (loading ? <PageSkeleton tiles={4} chart rows={6} /> : null) : <>
        <Strips workspace={workspace} onTab={setTab} onActivate={() => setPanel("activate")} />
        {tab !== "situation" && tab !== "simulator" ? <Band workspace={workspace} /> : null}
        {tab === "situation" ? <SituationTab workspace={workspace} onTab={setTab} onReading={() => { setWalletRequest({ kind: "reading" }); setTab("wallet"); }} /> : null}
        {tab === "register" ? <RegisterTab key={selected} workspace={workspace} portfolios={portfolios} onTab={setTab}
          onAdjust={(id) => { setWalletRequest({ kind: "adjust", transactionId: id }); setTab("wallet"); }} /> : null}
        {tab === "taxes" ? <SettlementsTab workspace={workspace} highlight={location.hash.startsWith("#settlement-") ? location.hash.slice(12) : null}
          onChanged={async (text) => { await refresh(); setMessage(text); }} /> : null}
        <div hidden={tab !== "simulator"}>
          <SimulatorTab key={selected} workspace={workspace} scenarios={scenarios}
            onScenarios={async () => { const items = await listTaxScenarios(selected); setScenarios(items); return items; }} />
        </div>
        <div hidden={tab !== "wallet"}>
          <WalletTab key={`${selected}-${workspace.wallet.revision}-${editorKey}`} workspace={workspace} wallets={wallets} portfolios={portfolios} accounts={accounts}
            request={walletRequest} onRequestHandled={requestHandled} canDelete={canDelete}
            onSave={async (values, text) => { await saveTaxWallet(values, workspace.wallet); await refresh(); setMessage(text); }}
            onReload={refresh}
            onActivate={() => setPanel("activate")}
            onDelete={() => void removeWallet()}
            onProfileConfirmed={async (name) => { await refresh(); setMessage(`Profilo di ${name} confermato: fiscalità e addebiti ricalcolati.`); }} />
        </div>
      </>}
      {newWalletPanel}
      {panel === "activate" && workspace ? <ActivationPanel workspace={workspace} accounts={accounts} onClose={() => setPanel(null)}
        onActivated={async () => { setPanel(null); await refresh(); setMessage("Addebiti automatici attivi: le imposte sono scritte sul conto."); }} /> : null}
    </section>
  </main>;
}

function pickWallet(wallets: TaxWallet[], portfolio: string | null) {
  return wallets.find((wallet) => portfolio && wallet.portfolio_ids.includes(portfolio))?.id ?? wallets[0]?.id ?? "";
}

/** Il nome dello zainetto come titolo, con il menu degli altri zainetti e
 *  "Nuovo zainetto": prima erano una select e un pannello sempre aperti. */
function WalletPicker({ wallets, current, accounts, portfolios, onChoose, onNew }: {
  wallets: TaxWallet[];
  current: TaxWallet;
  accounts: AccountSummary[];
  portfolios: PortfolioSummary[];
  onChoose: (id: string) => void;
  onNew: () => void;
}) {
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLDivElement>();
  const accountOf = (wallet: TaxWallet) => {
    const id = portfolios.find((item) => wallet.portfolio_ids.includes(item.id))?.account_id;
    return accounts.find((account) => account.id === id)?.name;
  };
  return <div className="popover-root popover-left tax-wallet-picker" ref={rootRef}>
    <button type="button" className="tax-wallet-button" aria-haspopup="true" aria-expanded={open} aria-label={`Zainetto fiscale: ${current.name}`} onClick={toggle}>
      {current.name}<Icon name="chev" size={18} />
    </button>
    {open ? <div className="popover menu" role="menu">
      {wallets.map((wallet) => <button key={wallet.id} type="button" role="menuitem" className={`menu-item${wallet.id === current.id ? " active" : ""}`}
        onClick={() => { setOpen(false); onChoose(wallet.id); }}>
        <span>{wallet.name}</span><small>{accountOf(wallet) ?? "senza conto"} · {plural(wallet.portfolio_ids.length, "portafoglio", "portafogli")}</small>
      </button>)}
      <div className="menu-group">
        <button type="button" role="menuitem" className="menu-item" onClick={() => { setOpen(false); onNew(); }}>
          <Icon name="plus" /><span>Nuovo zainetto</span><small>uno per conto</small>
        </button>
      </div>
    </div> : null}
  </div>;
}

function HeadMeta({ workspace, accounts, portfolios }: { workspace: TaxWorkspace; accounts: AccountSummary[]; portfolios: PortfolioSummary[] }) {
  const account = accounts.find((item) => item.id === workspace.ledger.account_id);
  const members = portfolios.filter((item) => workspace.wallet.portfolio_ids.includes(item.id));
  const reading = lastReading(workspace);
  return <>
    {account ? <span>Addebiti sul <Link to={`/accounts/${account.id}`}>{account.name}</Link></span> : <span>Conto per gli addebiti da scegliere</span>}
    <span>{members.length ? <>{plural(members.length, "portafoglio", "portafogli")}:{" "}
      {members.map((item, index) => <span key={item.id}>{index ? ", " : ""}<Link to={`/portfolios/real/${item.id}`}>{item.name}</Link></span>)}</> : "Nessun portafoglio"}</span>
    <span>{reading ? `Saldo di riferimento: lettura del ${formatDate(reading.as_of)}${workspace.wallet.snapshot_mode === "comparison" ? " (solo confronto)" : ""}`
      : workspace.wallet.confirmed_zero ? "Storico senza minus pregresse" : "Saldo iniziale da impostare"}</span>
  </>;
}

function TaxTabCount({ tab, workspace }: { tab: TaxTab; workspace: TaxWorkspace | null }) {
  if (!workspace) return null;
  if (tab === "register") return <span className="tab-count">{registerRows(workspace.ledger).length}</span>;
  if (tab === "taxes") {
    const open = workspace.ledger.settlements.filter((item) => !item.inline && item.status !== "booked").length;
    return open ? <span className="count-badge" title={plural(open, "addebito da fare", "addebiti da fare")}>{open}</span> : null;
  }
  if (tab === "wallet") {
    const suggested = workspace.suggested_profiles?.length ?? 0;
    return suggested ? <span className="count-badge" title={plural(suggested, "profilo da confermare", "profili da confermare")}>{suggested}</span> : null;
  }
  return null;
}

/** Gli avvisi in una striscia sola, e quella degli addebiti da attivare. */
function Strips({ workspace, onTab, onActivate }: { workspace: TaxWorkspace; onTab: (tab: TaxTab) => void; onActivate: () => void }) {
  const suggested = new Set(workspace.suggested_profiles ?? []);
  const names = [...new Map([...workspace.positions, ...workspace.transactions].map((item) => [item.card_id, item.card_name])).entries()]
    .filter(([id]) => suggested.has(id)).map(([, name]) => name);
  const items = [
    names.length ? <><b>{plural(names.length, "profilo da confermare", "profili da confermare")}.</b> {names.slice(0, 3).join(", ")}{names.length > 3 ? "…" : ""}: il profilo è suggerito dal tipo di strumento e decide se una plus compensa le minus (per esempio ETF contro ETC). Confermalo prima di confrontare il saldo con la banca.</> : null,
    !workspace.state.initialized ? <><b>Saldo iniziale da impostare.</b> Inserisci la lettura delle minus dalla banca o conferma che lo storico parte senza minus pregresse.</> : null,
    ...workspace.state.warnings.filter((warning) => !/saldo iniziale/i.test(warning)),
  ];
  const action = names.length || !workspace.state.initialized
    ? <button type="button" className="link-action" onClick={() => onTab("wallet")}>{names.length ? "Rivedi i profili" : "Apri lo zainetto"}</button>
    : undefined;
  return <>
    <WarnStrip items={items} action={action} />
    {!workspace.wallet.automatic ? <WarnStrip tone="info" items={[<><b>Addebiti automatici non ancora attivi.</b> Le imposte qui sotto sono calcolate, ma non sono scritte sul conto.</>]}
      action={<button type="button" className="button button-primary button-small" onClick={onActivate}>Attiva gli addebiti</button>} /> : null}
  </>;
}

/** La fascia delle schede diverse da Situazione: minus, scadenza dell'anno,
 *  imposte dell'anno, da addebitare. */
function Band({ workspace }: { workspace: TaxWorkspace }) {
  const state = workspace.state;
  const year = Number(state.as_of.slice(0, 4));
  const taxes = yearOf(workspace.ledger, year);
  const pending = workspace.ledger.settlements.filter((item) => !item.inline && item.status === "pending");
  return <MeasureStrip items={[
    { label: "Minus disponibili", value: formatCurrency(state.balance), detail: "equivalenti al 26 %" },
    { label: `Scadono il 31/12/${year}`, value: <span className={state.expiring_this_year > 0 ? "warn-text" : undefined}>{formatCurrency(state.expiring_this_year)}</span>, detail: state.expiring_this_year > 0 ? `origine ${year - 4}` : "niente in scadenza" },
    { label: `Imposte del ${year}`, value: formatCurrency(taxes.total), detail: taxes.avoided > 0 ? `${formatCurrency(taxes.avoided)} evitate con le minus` : "nessuna evitata con le minus" },
    { label: "Da addebitare", value: formatCurrency(workspace.ledger.summary.pending), detail: pending.length ? `prossimo il ${formatDate(pending[0].payment_date)}` : "niente in attesa" },
  ]} />;
}
