import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { getCashflow, getCurrencyHolding, listAccounts } from "../api/accounts";
import { getReminders } from "../api/admin";
import { refreshFxRates } from "../api/prices";
import { getWealthOverview } from "../api/wealth";
import CashflowPanel, { periodRange } from "../components/CashflowPanel";
import PageSkeleton from "../components/PageSkeleton";
import { portfolioColor } from "../components/WealthView";
import { SignedFigure } from "../components/ui/Figure";
import Icon from "../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../components/ui/Layout";
import { MoreMenu } from "../components/ui/Menu";
import { Pill } from "../components/ui/Pill";
import WarnStrip from "../components/ui/WarnStrip";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { errorMessage, formatCurrency, formatDate, formatInteger, formatPercent, plural } from "../lib/format";
import type { AccountSummary, CurrencyHolding, WealthOverview, WealthPortfolioItem } from "../types/wealth";
import { NewAccountPanel, TransferPanel } from "./accounts/AccountPanels";
import CurrencyHoldingCard from "./accounts/CurrencyHoldingCard";

/** Un conto con quello che ci tieni: la liquidità e i portafogli appoggiati. */
interface AccountRow {
  account: AccountSummary | null;
  /** Le sezioni in valuta del conto: la loro liquidità è dentro `cash`. */
  sections: AccountSummary[];
  portfolios: (WealthPortfolioItem & { color: string })[];
  cash: number | null;
  invested: number | null;
  total: number | null;
}

function sumOrNull(values: (number | null | undefined)[]): number | null {
  return values.reduce<number | null>((sum, value) => (sum == null || value == null ? null : sum + value), 0);
}

/**
 * Conti e intermediari, una pagina sola: ogni conto con la sua liquidità, i
 * portafogli che ci si appoggiano e il totale. Prima erano due viste con le
 * stesse righe e colonne diverse. Gli intermediari (conti con portafogli)
 * stanno sopra i conti bancari; un portafoglio senza conto ha una riga sua,
 * perché un totale che perde pezzi per strada non è un totale.
 */
export default function AccountsPage() {
  const navigate = useNavigate();
  const [accounts, setAccounts] = useState<AccountSummary[] | null>(null);
  const [overview, setOverview] = useState<WealthOverview | null>(null);
  const [totalBalance, setTotalBalance] = useState(0);
  const [fxWarnings, setFxWarnings] = useState<string[]>([]);
  const [interestDue, setInterestDue] = useState<Set<string>>(new Set());
  const [rest12, setRest12] = useState<number | null>(null);
  const [holding, setHolding] = useState<CurrencyHolding | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [fxRefreshing, setFxRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [params, setParams] = useSearchParams();
  const [panel, setPanel] = useState<"create" | "transfer" | null>(params.get("create") === "1" ? "create" : null);

  const listSequence = useRef(0);
  useHistoryRefresh(() => { void load(); });
  useEffect(() => { void load(); }, []);

  async function load() {
    const ticket = ++listSequence.current;
    setError("");
    try {
      const range = periodRange("12m");
      const [payload, wealth, reminders, cashflow, currencyHolding] = await Promise.all([
        listAccounts(),
        // Solo totali, portafogli e conti: senza la composizione, che è la parte lenta.
        getWealthOverview(true, true, false),
        getReminders().catch(() => null),
        getCashflow({ dateFrom: range.from, dateTo: range.to }).catch(() => null),
        getCurrencyHolding().catch(() => null),
      ]);
      if (ticket !== listSequence.current) return;
      setAccounts(payload.results);
      setTotalBalance(payload.total_balance);
      setFxWarnings(payload.warnings ?? []);
      setOverview(wealth);
      setInterestDue(new Set((reminders?.results ?? []).filter((item) => item.kind === "interest" && item.account_id).map((item) => item.account_id!)));
      setRest12(cashflow?.net ?? null);
      setHolding(currencyHolding);
      // Un giroconto non cambia il NUMERO dei conti ma cambia i movimenti: il
      // pannello dei flussi ha un caricamento suo e va avvisato.
      setReloadKey((current) => current + 1);
    } catch (currentError) {
      if (ticket === listSequence.current) setError(errorMessage(currentError));
    }
  }

  function closePanel() {
    setPanel(null);
    if (params.has("create")) { const next = new URLSearchParams(params); next.delete("create"); setParams(next, { replace: true }); }
  }

  async function updateFxRates() {
    setFxRefreshing(true);
    setError("");
    setMessage("");
    try {
      const payload = await refreshFxRates();
      const updated = payload.results.filter((row) => row.status === "updated");
      // Tre esiti e non due: senza valute estere non c'è niente da fare, con
      // valute già all'ultima seduta non c'è niente da scaricare.
      setMessage(
        updated.length
          ? `Tassi aggiornati: ${updated.map((row) => row.currency).join(", ")}.`
          : payload.results.length
            ? "Tassi già aggiornati: nessuna seduta nuova da scaricare."
            : "Nessuna valuta estera da aggiornare."
      );
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setFxRefreshing(false);
    }
  }

  if (!accounts || !overview) {
    return <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={5} />}
    </main>;
  }

  const colored = overview.portfolios.map((portfolio, index) => ({ ...portfolio, color: portfolioColor(portfolio.color_index ?? index) }));
  // Una sezione in valuta sta sotto il suo conto: liquidità e totale sono del conto.
  const rows: AccountRow[] = accounts.filter((account) => !account.parent_account_id).map((account) => {
    const portfolios = colored.filter((portfolio) => portfolio.account_id === account.id);
    const sections = accounts.filter((item) => item.parent_account_id === account.id);
    const cash = sumOrNull([account, ...sections].map((item) => item.balance_eur));
    const invested = portfolios.length ? sumOrNull(portfolios.map((portfolio) => portfolio.market_value)) : 0;
    return { account, sections, portfolios, cash, invested, total: cash == null || invested == null ? null : cash + invested };
  });
  const orphans = colored.filter((portfolio) => !portfolio.account_id || !accounts.some((account) => account.id === portfolio.account_id));
  const brokers = rows.filter((row) => row.portfolios.length).sort((left, right) => (right.total ?? 0) - (left.total ?? 0));
  const banks = rows.filter((row) => !row.portfolios.length).sort((left, right) => (right.total ?? 0) - (left.total ?? 0));
  if (orphans.length) {
    const invested = sumOrNull(orphans.map((portfolio) => portfolio.market_value));
    brokers.push({ account: null, sections: [], portfolios: orphans, cash: null, invested, total: invested });
  }
  const invested = sumOrNull(colored.map((portfolio) => portfolio.market_value));
  const brokerAccounts = rows.filter((row) => row.portfolios.length).length;
  const scale = Math.max(...[...brokers, ...banks].map((row) => row.total ?? 0), 0);

  return (
    <main className="workspace-page">
      <section className="page-section accounts-page">
        <div className="page-band full-bleed">
          <PageHead
            title="Conti e intermediari"
            help={<GuideHelp topic="creare-conto" />}
            meta={<>
              <span>{plural(accounts.length, "conto", "conti")}</span>
              <span>Liquidità <b className="figure">{formatCurrency(totalBalance)}</b></span>
              <span>Investimenti appoggiati <b className="figure">{formatCurrency(invested)}</b></span>
            </>}
            actions={<>
              <button type="button" className="button button-primary" onClick={() => setPanel("create")}><Icon name="plus" />Nuovo conto</button>
              <button type="button" className="button" disabled={accounts.length < 2}
                title={accounts.length < 2 ? "Per un giroconto servono almeno due conti." : undefined}
                onClick={() => setPanel("transfer")}><Icon name="swap" />Giroconto</button>
              <MoreMenu label="Altre azioni sui conti" items={[
                { label: fxRefreshing ? "Aggiorno i cambi…" : "Aggiorna i cambi", icon: "refresh", hint: "per i conti in valuta", disabled: fxRefreshing, onSelect: () => void updateFxRates() },
              ]} />
            </>}
          />
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {message ? <div className="status-banner">{message}</div> : null}
        <WarnStrip items={fxWarnings} />

        <MeasureStrip items={[
          { label: "Liquidità", value: formatCurrency(totalBalance), detail: plural(accounts.length, "conto", "conti") },
          { label: "Investimenti appoggiati", value: formatCurrency(invested), detail: `${plural(colored.length, "portafoglio", "portafogli")} su ${plural(brokerAccounts, "conto", "conti")}` },
          { label: "Totale", value: formatCurrency(overview.total_wealth), detail: "come il patrimonio completo" },
          { label: "Rimasto in 12 mesi", value: <SignedFigure value={rest12} />, detail: "entrate meno uscite" },
        ]} />

        <Card title="Conti" aside={<span className="legend">
          <span><i className="legend-dot" style={{ background: "var(--measured)" }} />Investimenti</span>
          <span><i className="legend-dot" style={{ background: "var(--chart-cash)" }} />Liquidità</span>
        </span>}>
          {accounts.length || orphans.length ? <div className="table-wrap"><table className="data-table accounts-table">
            <thead><tr>
              <th>Conto</th><th>Portafogli appoggiati</th><th className="num">Liquidità</th><th className="num">Investimenti</th>
              <th className="num">Totale</th><th>Composizione</th><th className="num">Movimenti</th><th aria-hidden="true" />
            </tr></thead>
            <tbody>
              {([["Intermediari", "conti con portafogli appoggiati", brokers], ["Conti bancari", "solo liquidità", banks]] as const).map(([label, hint, group]) => group.length ? <Fragment key={label}>
                <tr className="group-row">
                  <td colSpan={2}>{label}<span className="sub">{hint}</span></td>
                  <td className="num">{formatCurrency(sumOrNull(group.filter((row) => row.account).map((row) => row.cash)))}</td>
                  <td className="num">{group === brokers ? formatCurrency(sumOrNull(group.map((row) => row.invested))) : ""}</td>
                  <td className="num">{formatCurrency(sumOrNull(group.map((row) => row.total)))}</td>
                  <td colSpan={3} />
                </tr>
                {group.map((row) => <AccountLine key={row.account?.id ?? "orphans"} row={row} scale={scale} interestDue={Boolean(row.account && interestDue.has(row.account.id))}
                  onOpen={(id) => navigate(`/accounts/${id}`)} />)}
              </Fragment> : null)}
            </tbody>
            <tfoot><tr>
              <td colSpan={2}>Totale · {plural(accounts.length, "conto", "conti")}</td>
              <td className="num">{formatCurrency(totalBalance)}</td>
              <td className="num">{formatCurrency(invested)}</td>
              <td className="num">{formatCurrency(overview.total_wealth)}</td>
              <td colSpan={3} />
            </tr></tfoot>
          </table></div> : <div className="empty-state">
            <p>Nessun conto salvato: è il punto di partenza di tutto il Patrimonio.</p>
            <button type="button" className="button button-primary" onClick={() => setPanel("create")}><Icon name="plus" />Crea il primo conto</button>
          </div>}
          <p className="small muted accounts-note">Un conto diventa "intermediario" quando un portafoglio vi si appoggia: è lì che si dichiara anche quanto costa un eseguito.</p>
        </Card>

        {holding?.years.length ? <CurrencyHoldingCard holding={holding} /> : null}

        <CashflowPanel title="Entrate e uscite di tutti i conti" reloadKey={reloadKey} />

        {panel === "create" ? <NewAccountPanel onClose={closePanel} onCreated={async (account) => {
          closePanel();
          setMessage(`Conto "${account.name}" creato.`);
          await load();
        }} /> : null}
        {panel === "transfer" ? <TransferPanel accounts={accounts} onClose={closePanel} onDone={async () => {
          closePanel();
          setMessage("Giroconto registrato.");
          await load();
        }} /> : null}
      </section>
    </main>
  );
}

function AccountLine({ row, scale, interestDue, onOpen }: {
  row: AccountRow;
  scale: number;
  interestDue: boolean;
  onOpen: (accountId: string) => void;
}) {
  const { account } = row;
  const width = (value: number | null) => scale > 0 ? `${(Math.max(value ?? 0, 0) / scale) * 100}%` : "0";
  return <><tr className={account ? "clickable-row" : undefined} onClick={(event) => {
    if (account && !(event.target as HTMLElement).closest("a")) onOpen(account.id);
  }}>
    <td>
      {account ? <>
        <span className="account-name-line">
          <Link className="row-name" to={`/accounts/${account.id}`}>{account.name}</Link>
          {account.interest_rate ? <Pill plain>{formatPercent(account.interest_rate, 2)} lordo</Pill> : null}
          {interestDue ? <Pill tone="estimate">interessi da registrare</Pill> : null}
        </span>
        {account.description ? <span className="sub">{account.description}</span> : null}
      </> : <>
        <strong>Senza conto</strong>
        <span className="sub">contano con il controvalore, non con la liquidità</span>
      </>}
    </td>
    <td>{row.portfolios.length
      ? <span className="account-portfolios">{row.portfolios.map((portfolio) => <Link key={portfolio.portfolio_id} to={`/portfolios/real/${portfolio.portfolio_id}`}>
        <i className="legend-dot" style={{ background: portfolio.color }} />{portfolio.name}
      </Link>)}</span>
      : <span className="muted">—</span>}</td>
    <td className="num">
      {account ? formatCurrency(account.balance, account.currency) : ""}
      {account && account.currency !== "EUR" ? <span className="sub">{account.balance_eur == null ? "cambio mancante" : `≈ ${formatCurrency(account.balance_eur)}`}</span> : null}
      {row.sections.length ? <span className="sub">con le sezioni {row.cash == null ? "cambio mancante" : `≈ ${formatCurrency(row.cash)}`}</span> : null}
    </td>
    <td className="num">{row.portfolios.length ? formatCurrency(row.invested) : <span className="muted">—</span>}</td>
    <td className="num"><strong>{formatCurrency(row.total)}</strong></td>
    <td>
      <span className="composition-bar" role="img" aria-label={`Investimenti ${formatCurrency(row.invested)}, liquidità ${formatCurrency(row.cash)}`}>
        {row.invested ? <span style={{ width: width(row.invested), background: "var(--measured)" }} /> : null}
        {row.cash ? <span style={{ width: width(row.cash), background: "var(--chart-cash)" }} /> : null}
      </span>
    </td>
    <td className="num">
      {account ? <>{formatInteger(account.movement_count)}{account.last_movement_date ? <span className="sub">ultimo {formatDate(account.last_movement_date)}</span> : null}</> : ""}
    </td>
    <td className="chev-cell">{account ? <Icon name="right" size={14} /> : null}</td>
  </tr>
  {row.sections.map((section) => <tr key={section.id} className="clickable-row account-section-row" onClick={(event) => {
    if (!(event.target as HTMLElement).closest("a")) onOpen(section.id);
  }}>
    <td><span className="account-name-line">
      <Link className="row-name" to={`/accounts/${section.id}`}>{section.name}</Link>
      <Pill plain>sezione {section.currency}</Pill>
    </span></td>
    <td><span className="muted">—</span></td>
    <td className="num">
      {formatCurrency(section.balance, section.currency)}
      <span className="sub">{section.balance_eur == null ? "cambio mancante" : `≈ ${formatCurrency(section.balance_eur)}`}</span>
    </td>
    <td /><td /><td />
    <td className="num">{formatInteger(section.movement_count)}{section.last_movement_date ? <span className="sub">ultimo {formatDate(section.last_movement_date)}</span> : null}</td>
    <td className="chev-cell"><Icon name="right" size={14} /></td>
  </tr>)}
  </>;
}
