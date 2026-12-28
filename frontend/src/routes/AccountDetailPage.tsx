import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import {
  deleteAccount,
  getAccount,
  getInterestSuggestions,
  listAccounts,
  listMovementCategories,
  movementsExportUrl,
  updateAccount
} from "../api/accounts";
import { listPortfolios } from "../api/portfolios";
import { getAccountHistory, getAccountOverview, loadBenchmarkOptions } from "../api/wealth";
import { useAuth } from "../auth/AuthContext";
import CashflowPanel from "../components/CashflowPanel";
import { useConfirm } from "../components/ConfirmDialog";
import EditDetailsButton, { type NameAndDescription } from "../components/EditDetailsButton";
import PageSkeleton from "../components/PageSkeleton";
import type { BenchmarkOption } from "../components/ValueHistoryPanel";
import WealthView from "../components/WealthView";
import Icon from "../components/ui/Icon";
import { Card, PageHead, type Measure } from "../components/ui/Layout";
import { MoreMenu } from "../components/ui/Menu";
import { Pill } from "../components/ui/Pill";
import ViewTabs, { TabCount } from "../components/ui/ViewTabs";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryDraft, useHistoryRefresh } from "../history/HistoryProvider";
import { useWealthMode } from "../hooks/useWealthMode";
import { decodeBenchmark } from "../lib/benchmarks";
import { errorMessage, formatCurrency, formatInteger, formatPercent, plural } from "../lib/format";
import type { AccountSummary, InterestSuggestion, MovementCategory, WealthOverview } from "../types/wealth";
import type { PortfolioSummary } from "../types/portfolio";
import { NewAccountPanel, TransferPanel } from "./accounts/AccountPanels";
import BalanceCard from "./accounts/BalanceCard";
import InterestCard from "./accounts/InterestCard";
import MovementPanel, { draftFromMovement, emptyMovementDraft, isDraftDirty, type MovementDraft } from "./accounts/MovementPanel";
import MovementsTable from "./accounts/MovementsTable";
import SettingsTab from "./accounts/SettingsTab";
import UpcomingChargesCard from "./accounts/UpcomingChargesCard";
import { ACCOUNT_TABS, FREQUENCIES, hasFees, tradeCost, type AccountTab } from "./accounts/model";

export default function AccountDetailPage() {
  const { accountId } = useParams();
  return <AccountDetailContent key={accountId} accountId={accountId ?? ""} />;
}

/**
 * Il dettaglio di un conto, a schede come il portafoglio: Movimenti, Presso
 * l'intermediario (solo se al conto si appoggiano portafogli), Entrate e
 * uscite, Impostazioni. Nuovo movimento e Giroconto si aprono nel pannello
 * laterale dalla testata.
 */
function AccountDetailContent({ accountId }: { accountId: string }) {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [params, setParams] = useSearchParams();
  const [account, setAccount] = useState<AccountSummary | null>(null);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [portfolios, setPortfolios] = useState<PortfolioSummary[]>([]);
  const [categories, setCategories] = useState<MovementCategory[]>([]);
  const [interest, setInterest] = useState<InterestSuggestion[]>([]);
  // Cresce a ogni modifica: le schede con un caricamento proprio si rileggono.
  const [version, setVersion] = useState(0);
  const [panel, setPanel] = useState<"movement" | "transfer" | "section" | null>(null);
  const [draft, setDraft] = useState<MovementDraft>(emptyMovementDraft);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const requested = params.get("tab") as AccountTab | null;
  const tab: AccountTab = requested && ACCOUNT_TABS.some((item) => item.value === requested) ? requested : "movements";
  const setTab = (next: AccountTab) => {
    const nextParams = new URLSearchParams(params);
    if (next === "movements") nextParams.delete("tab"); else nextParams.set("tab", next);
    setParams(nextParams);
  };

  const sequence = useRef(0);
  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const [detail, list, portfolioList, suggestions] = await Promise.all([
        getAccount(accountId),
        listAccounts(),
        listPortfolios().catch(() => null),
        getInterestSuggestions(accountId).catch(() => null)
      ]);
      if (ticket !== sequence.current) return;
      setAccount(detail);
      setAccounts(list.results);
      setPortfolios((portfolioList?.results ?? []).filter((item) => item.kind === "real" && item.account_id === accountId));
      setInterest(suggestions?.results ?? []);
      setVersion((current) => current + 1);
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, [accountId]);

  useEffect(() => { void load(); }, [load]);
  useHistoryRefresh(() => { void load(); });
  useHistoryDraft("account-movement", isDraftDirty(draft), async () => { setDraft(emptyMovementDraft()); });
  useEffect(() => {
    // Le categorie arrivano dalla API: erano una costante copiata nel frontend.
    listMovementCategories().then((payload) => setCategories(payload.results), () => setCategories([]));
  }, []);

  async function changed(text: string) {
    setMessage(text);
    setError("");
    await load();
  }

  async function saveDetails(details: NameAndDescription) {
    const updated = await updateAccount(accountId, details);
    setAccount((current) => current ? { ...current, name: updated.name, description: updated.description } : current);
    setMessage("Dettagli del conto aggiornati.");
  }

  async function removeAccount() {
    if (!account) return;
    const ok = await confirm({
      title: "Elimina conto",
      message: `Vuoi eliminare il conto "${account.name}" e i suoi ${formatInteger(account.movement_count)} movimenti?`,
      confirmLabel: "Elimina",
      danger: true
    });
    if (!ok) return;
    try {
      await deleteAccount(accountId);
      navigate("/accounts");
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  if (!account) {
    return <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={2} chart rows={6} />}
    </main>;
  }

  const broker = account.linked_portfolio_count > 0;
  /** Il conto principale, se questa è una sua sezione in valuta. */
  const parent = account.parent_account_id ? accounts.find((item) => item.id === account.parent_account_id) ?? null : null;
  const sections = accounts.filter((item) => item.parent_account_id === account.id);
  const sectionCash = [account, ...sections].reduce<number | null>((sum, item) => sum == null || item.balance_eur == null ? null : sum + item.balance_eur, 0);
  const shownTab = tab === "broker" && !broker ? "movements" : tab;
  const frequency = FREQUENCIES.find((item) => item.value === account.interest_frequency)?.label.toLowerCase();
  const meta = <>
    {parent ? <span>Sezione in {account.currency} di <Link to={`/accounts/${parent.id}`}>{parent.name}</Link></span> : null}
    {broker ? <span>{plural(portfolios.length || account.linked_portfolio_count, "portafoglio", "portafogli")}:{" "}
      {portfolios.map((item, index) => <span key={item.id}>{index ? ", " : ""}<Link to={`/portfolios/real/${item.id}`}>{item.name}</Link></span>)}
    </span> : account.interest_rate ? <span>
      Interessi {formatPercent(account.interest_rate, 2)} lordo{frequency ? `, ${frequency.replace(/e$/, "i")}` : ""}, ritenuta {formatPercent(account.interest_tax_rate, 0)}
    </span> : null}
    <span>{account.currency}</span>
    <span>saldo iniziale {formatCurrency(account.opening_balance, account.currency)}</span>
    {account.description ? <span>{account.description}</span> : null}
  </>;

  const dangerZone = <section className="card danger-zone settings-wide">
    <div>
      <h2>Elimina conto</h2>
      <p>{sections.length
        ? `Il conto ha ${plural(sections.length, "sezione in valuta", "sezioni in valuta")} (${sections.map((item) => item.currency).join(", ")}): eliminale prima del conto principale.`
        : broker
        ? `${account.linked_portfolio_count === 1 ? "Al conto si appoggia il portafoglio" : "Al conto si appoggiano i portafogli"} ${portfolios.map((item) => item.name).join(", ")}: ${account.linked_portfolio_count === 1 ? "collegalo" : "collegali"} a un altro conto prima di eliminarlo.`
        : `Elimina il conto e i suoi ${plural(account.movement_count, "movimento", "movimenti")}. Si annulla dalla Cronologia.`}</p>
    </div>
    <button type="button" className="button button-danger" disabled={!canDelete || broker || sections.length > 0} onClick={() => void removeAccount()}>Elimina {parent ? "sezione" : "conto"}</button>
  </section>;

  return (
    <main className="workspace-page">
      <section className="page-section account-detail">
        <div className="page-band full-bleed">
          <PageHead
            back={parent ? { to: `/accounts/${parent.id}`, label: parent.name } : { to: "/accounts", label: "Conti e intermediari" }}
            title={account.name}
            badges={<Pill plain>{parent ? `Sezione ${account.currency}` : broker ? "Intermediario" : "Conto bancario"}</Pill>}
            help={<GuideHelp topic={shownTab === "settings" ? "interessi-commissioni" : "movimenti"} />}
            meta={meta}
            actions={<>
              <button type="button" className="button button-primary" onClick={() => setPanel("movement")}><Icon name="plus" />Nuovo movimento</button>
              <button type="button" className="button" disabled={accounts.length < 2}
                title={accounts.length < 2 ? "Per un giroconto servono almeno due conti." : undefined}
                onClick={() => setPanel("transfer")}><Icon name="swap" />Giroconto</button>
              <EditDetailsButton key={account.id} icon name={account.name} description={account.description} subject="conto" onSave={saveDetails} />
              <MoreMenu label="Altre azioni sul conto" items={[
                ...(account.movement_count ? [{ label: "Esporta i movimenti", icon: "download" as const, hint: "CSV", onSelect: () => { window.location.href = movementsExportUrl(accountId); } }] : []),
                ...(portfolios.length ? [{ label: "Zainetto fiscale", icon: "folder" as const, to: `/tax?portfolio=${portfolios[0].id}` }] : []),
                ...(parent ? [] : [{ label: "Aggiungi sezione in valuta", icon: "plus" as const, hint: "conto multivaluta", onSelect: () => setPanel("section") }]),
                ...(canDelete ? [{ label: "Elimina conto", icon: "x" as const, danger: true, separated: true, onSelect: () => setTab("settings") }] : []),
              ]} />
            </>}
          />
          <ViewTabs label="Viste del conto" tabs={ACCOUNT_TABS.filter((item) => item.value !== "broker" || broker)}
            active={shownTab} onChoose={setTab}
            after={(value) => value === "movements" ? <TabCount value={formatInteger(account.movement_count)} /> : null} />
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {message ? <div className="status-banner">{message}</div> : null}

        <div className="account-tab" hidden={shownTab !== "movements"}>
          {sections.length ? <Card title="Sezioni in valuta" aside={<button type="button" className="button button-small" onClick={() => setPanel("section")}><Icon name="plus" />Aggiungi sezione</button>}>
            <ul className="account-sections">
              {sections.map((item) => <li key={item.id}>
                <Link className="row-name" to={`/accounts/${item.id}`}>{item.name}</Link>
                <b className="figure">{formatCurrency(item.balance, item.currency)}</b>
                <span className="muted">{item.balance_eur == null ? "cambio mancante" : `≈ ${formatCurrency(item.balance_eur)}`}</span>
                <span className="muted">{plural(item.movement_count, "movimento", "movimenti")}</span>
              </li>)}
            </ul>
            <p className="small muted">Le operazioni dei portafogli regolate in valuta muovono la sezione in quella valuta. Liquidità del conto con le sezioni: <b className="figure">{sectionCash == null ? "cambio mancante" : formatCurrency(sectionCash)}</b>.</p>
          </Card> : null}
          {interest.length ? <InterestCard accountId={accountId} suggestions={interest} onChanged={changed} /> : null}
          {parent ? null : <UpcomingChargesCard account={account} version={version} />}
          <BalanceCard account={account} version={version} />
          <MovementsTable account={account} categories={categories} version={version} onChanged={changed}
            onEdit={(movement) => { setDraft(draftFromMovement(movement)); setPanel("movement"); }} />
        </div>

        {shownTab === "broker" ? <BrokerTab account={account} cash={sectionCash} version={version} /> : null}
        {shownTab === "flows" ? <CashflowPanel accountId={accountId} reloadKey={version} /> : null}
        <SettingsTab account={account} hidden={shownTab !== "settings"} onSaved={changed} dangerZone={dangerZone} />

        {panel === "movement" ? <MovementPanel account={account} categories={categories} draft={draft} onDraft={setDraft}
          onClose={() => setPanel(null)}
          onSaved={async (text, keepOpen) => {
            setDraft((current) => keepOpen ? { ...emptyMovementDraft(), direction: current.direction, category: current.category, date: current.date } : emptyMovementDraft());
            if (!keepOpen) setPanel(null);
            await changed(text);
          }} /> : null}
        {panel === "section" ? <NewAccountPanel parent={account} taken={[account.currency, ...sections.map((item) => item.currency)]}
          onClose={() => setPanel(null)}
          onCreated={async (created) => { setPanel(null); await changed(`Sezione "${created.name}" aggiunta.`); }} /> : null}
        {panel === "transfer" ? <TransferPanel accounts={accounts} defaultTo={accountId} onClose={() => setPanel(null)}
          onDone={async () => { setPanel(null); await changed("Giroconto registrato."); }} /> : null}
      </section>
    </main>
  );
}

/** Presso l'intermediario: la vista aggregata ristretta al conto, con una fascia
 *  che aggiunge il costo di un eseguito e le imposte da addebitare. */
function BrokerTab({ account, cash, version }: { account: AccountSummary; cash: number | null; version: number }) {
  const { includeAccounts, setIncludeAccounts } = useWealthMode();
  const [overview, setOverview] = useState<WealthOverview | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkOption[]>([]);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const result = await getAccountOverview(account.id, includeAccounts);
      if (ticket === sequence.current) setOverview(result);
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, [account.id, includeAccounts]);
  useEffect(() => { void load(); }, [load, version]);
  useEffect(() => { loadBenchmarkOptions().then(setBenchmarks, () => undefined); }, []);
  const fetchHistory = useCallback(
    (start?: string, benchmark?: string) => getAccountHistory(account.id, start, decodeBenchmark(benchmark), includeAccounts),
    [account.id, includeAccounts]
  );

  if (!overview) return error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={5} chart rows={2} />;
  const invested = overview.totals.market_value ?? null;
  const pending = overview.totals.taxes_pending ?? 0;
  const measures: Measure[] = [
    { label: "Liquidità del conto", value: formatCurrency(cash), detail: cash === account.balance_eur ? "sul conto" : "con le sezioni in valuta" },
    { label: "Investimenti", value: formatCurrency(invested), detail: plural(overview.portfolios.length, "portafoglio", "portafogli") },
    { label: `Totale presso ${account.name}`, value: formatCurrency(invested == null || cash == null ? null : invested + cash), detail: "liquidità più investimenti" },
    hasFees(account)
      ? { label: "Costo di un eseguito", value: formatCurrency(tradeCost(2000, account)), detail: <>su 2.000 € · {account.fee_max == null ? "senza tetto" : `max ${formatCurrency(account.fee_max)}`}</> }
      : { label: "Costo di un eseguito", value: "non dichiarato", detail: "si imposta nelle Impostazioni" },
    { label: "Imposte da addebitare", value: formatCurrency(pending), detail: <Link to="/tax">nella Fiscalità</Link> },
  ];
  return <>
    {error ? <div className="error-banner">{error}</div> : null}
    <WealthView
      embedded
      overview={overview}
      includeAccounts={includeAccounts}
      onModeChange={setIncludeAccounts}
      fetchHistory={fetchHistory}
      variant="aggregate"
      accountId={account.id}
      title={account.name}
      historyTitle="Andamento presso questo intermediario"
      benchmarks={benchmarks}
      measures={measures}
      onRefreshed={load}
    />
  </>;
}
