import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";

import PageSkeleton from "./PageSkeleton";
import SegmentedControl from "./SegmentedControl";
import CompositionExposure from "./CompositionExposure";
import { RefreshPanel } from "./RefreshPanel";
import ValueHistoryPanel from "./ValueHistoryPanel";
import type { BenchmarkOption } from "./ValueHistoryPanel";
import Donut from "./ui/Donut";
import { DeltaChip, SignedFigure } from "./ui/Figure";
import Icon from "./ui/Icon";
import { Card, MeasureStrip, PageHead, type Measure } from "./ui/Layout";
import { SplitButton } from "./ui/Menu";
import { PricesPill } from "./ui/Pill";
import ResultLedger, { splitIncome } from "./ui/ResultLedger";
import Spark from "./ui/Spark";
import StackBar, { type StackPart } from "./ui/StackBar";
import Switch from "./ui/Switch";
import WarnStrip from "./ui/WarnStrip";
import type { RefreshScope } from "../api/refresh";
import { getCashflow } from "../api/accounts";
import { useHistoryVersion } from "../history/HistoryProvider";
import { QUOTES_UPDATED, useRefresh } from "../hooks/useRefresh";
import { ASSET_CLASS_COLORS } from "../lib/assetAllocation";
import { formatCurrency, formatDate, formatInteger, formatPercent, formatTime, formatWeight, plural } from "../lib/format";
import { todayIsoDate } from "../lib/dates";
import type { PortfolioHistory, PricesAsOf, WealthCrypto, WealthOverview } from "../types/wealth";

/** Il colore di un portafoglio nelle viste aggregate: segue l'ordine della risposta. */
/** Il colore di un portafoglio reale dalla sua posizione fra tutti, in ordine di
 *  creazione (`color_index`, o l'ordine di `listPortfolios("real")`). */
export const portfolioColor = (index: number) => `var(--chart-${(index % 10) + 1})`;

/**
 * La vista aggregata riusata dal Patrimonio (tutti i portafogli), dai Gruppi
 * (un sottoinsieme) e dagli Intermediari (un conto e i suoi portafogli).
 * Dall'alto: testata con la pillola dei prezzi e "Aggiorna prezzi"; striscia
 * degli avvisi; il valore con il suo andamento accanto al risultato scritto come
 * un estratto conto; una fascia di misure; l'andamento dettagliato a tutta
 * larghezza; portafogli e conti; in fondo dove sta il patrimonio e la
 * composizione degli investimenti.
 *
 * La scelta includeAccounts vale sia per i totali sia per la curva. Nel
 * Patrimonio sta nella testata; nel gruppo e nel conto dentro la card del valore.
 *
 * Con `refreshScope` compare "Aggiorna prezzi": lo scope lo passa la pagina,
 * perché è l'unica a sapere se sta guardando il patrimonio intero o un gruppo.
 * La deduplica delle schede in comune la fa il backend.
 */
export default function WealthView({
  overview,
  includeAccounts,
  onModeChange,
  fetchHistory,
  eyebrow,
  title,
  historyTitle,
  benchmarks,
  refreshScope,
  onRefreshed,
  variant = "overview",
  help,
  meta,
  back,
  accountId,
  headActions,
  embedded = false,
  measures,
  crypto,
}: {
  overview: WealthOverview;
  includeAccounts: boolean;
  onModeChange: (include: boolean) => void;
  fetchHistory: (start?: string, benchmark?: string) => Promise<PortfolioHistory>;
  eyebrow?: string;
  title: string;
  historyTitle: string;
  benchmarks?: BenchmarkOption[];
  refreshScope?: RefreshScope;
  /** Ricaricare i totali dopo l'aggiornamento: i prezzi nuovi cambiano ogni
   *  numero della vista, e lasciarli fermi sarebbe la bugia più visibile. */
  onRefreshed?: () => void | Promise<void>;
  /** "overview" è il Patrimonio; "aggregate" il gruppo e il conto. */
  variant?: "overview" | "aggregate";
  help?: ReactNode;
  meta?: ReactNode;
  back?: { to: string; label: string };
  /** Nel dettaglio di un conto: le entrate e uscite da inizio anno sono le sue. */
  accountId?: string;
  /** Comandi della pagina prima della pillola dei prezzi (Modifica del gruppo). */
  headActions?: ReactNode;
  /** Dentro una scheda di un'altra pagina (il conto): senza testata né
   *  aggiornamento dei prezzi, che stanno nella testata della pagina. */
  embedded?: boolean;
  /** Una fascia propria sopra la sintesi; senza, il Patrimonio ha la sua e la
   *  vista aggregata nessuna. */
  measures?: Measure[];
  /** Solo nel Patrimonio di chi ha le cripto: l'interruttore «Con le cripto». */
  crypto?: { include: boolean; onChange: (include: boolean) => void };
}) {
  const totals = overview.totals;
  const overviewCurrent = overview.includes_accounts === includeAccounts
    && (!crypto || !overview.crypto || overview.crypto.included === crypto.include);
  const refresh = useRefresh();
  // Due stati e non uno: prezzi e sottostanti sono due lavori diversi, e un
  // pannello solo mostrerebbe l'esito dell'ultimo al posto di quello in corso.
  const holdings = useRefresh();
  const busy = refresh.running || holdings.running;
  const [historyRevision, setHistoryRevision] = useState(0);
  const refreshedHistory = useCallback((start?: string, benchmark?: string) => fetchHistory(start, benchmark), [fetchHistory, historyRevision]);
  const year = useYearChange(refreshedHistory, includeAccounts, accountId);
  // Quotazioni portate dall'aggiornamento automatico: solo i valori correnti,
  // la curva storica non cambia.
  const latestRefreshed = useRef(onRefreshed); latestRefreshed.current = onRefreshed;
  useEffect(() => {
    const reload = () => void latestRefreshed.current?.();
    window.addEventListener(QUOTES_UPDATED, reload);
    return () => window.removeEventListener(QUOTES_UPDATED, reload);
  }, []);

  async function refreshEverything(force = false) {
    if (!refreshScope) return;
    const summary = await refresh.run(refreshScope, { force });
    if (summary) {
      await onRefreshed?.();
      setHistoryRevision(version => version + 1);
    }
  }

  /** Il sottostante dei fondi di tutti i portafogli della vista, deduplicato:
   *  lo stesso ETF in cinque portafogli si scarica una volta. */
  async function refreshHoldings(force = false) {
    if (!refreshScope) return;
    const summary = await holdings.run(refreshScope, { targets: ["holdings"], force });
    if (summary) {
      await onRefreshed?.();
      setHistoryRevision(version => version + 1);
    }
  }

  const modeControl = <SegmentedControl
    ariaLabel="Vista della panoramica"
    value={includeAccounts ? "wealth" : "investments"}
    onChange={(value) => onModeChange(value === "wealth")}
    small={variant === "aggregate"}
    options={[
      { value: "investments", label: "Solo investimenti" },
      { value: "wealth", label: variant === "overview" ? "Patrimonio completo" : "Con la liquidità" },
    ]}
  />;

  const actions = <>
    {variant === "overview" ? modeControl : null}
    {variant === "overview" && crypto && includeAccounts ? <Switch checked={crypto.include} onChange={crypto.onChange}>Con le cripto</Switch> : null}
    {headActions}
    <PricesPill asOf={overview.prices_as_of} />
    {refreshScope ? <SplitButton
      label={refresh.running || holdings.running ? "Aggiornamento…" : "Aggiorna prezzi"}
      icon="refresh"
      disabled={busy}
      onClick={() => void refreshEverything()}
      menuLabel="Altri aggiornamenti"
      items={[
        { label: "Prezzi attuali e storici", icon: "refresh", onSelect: () => void refreshEverything() },
        { label: "Aggiorna sottostanti", icon: "chart", hint: "composizione dei fondi", onSelect: () => void refreshHoldings() },
        { label: "Forza l'aggiornamento", icon: "download", hint: "anche se recenti", separated: true, onSelect: () => void refreshEverything(true) },
      ]}
    /> : null}
  </>;

  const portfolios = overview.portfolios;
  const investedValue = totals.market_value ?? (portfolios.length ? null : 0);
  const income = splitIncome(totals);
  const cash = overview.accounts_total_balance;
  const heroValue = includeAccounts ? overview.total_wealth : investedValue;
  const aggregate = variant === "aggregate";
  // Il blocco delle cripto: c'è solo nel Patrimonio completo di chi le ha.
  const cryptoBlock = includeAccounts && !aggregate ? overview.crypto ?? null : null;
  const cryptoPart: StackPart[] = cryptoBlock?.included
    ? [{ key: "crypto", label: "Cripto", value: cryptoBlock.total_eur, color: "var(--chart-crypto)" }]
    : [];
  const head = <PageHead eyebrow={eyebrow} title={title} help={help} meta={meta} back={back} actions={actions} />;
  const split: StackPart[] = aggregate
    ? [
      ...portfolios.map((portfolio, index): StackPart => ({ key: portfolio.portfolio_id, label: portfolio.name, value: portfolio.market_value ?? 0, color: portfolioColor(portfolio.color_index ?? index) })),
      ...(includeAccounts ? [{ key: "cash", label: "Liquidità", value: cash, color: "var(--chart-cash)" }] : []),
    ]
    : [
      { key: "cash", label: "Liquidità", value: cash, color: "var(--chart-cash)" },
      { key: "invested", label: "Investimenti", value: investedValue ?? 0, color: "var(--measured)" },
      ...cryptoPart,
    ];

  return (
    <section className="page-section wealth-view">
      {embedded ? null : aggregate ? <div className="page-band full-bleed">{head}</div> : head}

      {refreshScope && !embedded ? <>
        <RefreshPanel state={refresh} onForce={() => void refreshEverything(true)} />
        <RefreshPanel state={holdings} variant="holdings" onForce={() => void refreshHoldings(true)} />
      </> : null}

      {overviewCurrent ? <>
        {/* Senza testata la pillola dei prezzi starebbe fuori vista: va qui. */}
        {embedded && overview.prices_as_of ? <div className="wealth-embedded-prices"><PricesPill asOf={overview.prices_as_of} /></div> : null}
        {measures ? <MeasureStrip items={measures} /> : null}
        <WarnStrip items={[...new Set(overview.warnings)]} />

        <div className="wealth-hero">
          <article className="card wealth-card">
            <div className="wealth-card-top">
              <div className="wealth-card-figure">
                <span className="label">{includeAccounts ? (variant === "overview" ? "Patrimonio totale" : "Valore con la liquidità") : "Valore degli investimenti"}</span>
                <strong className="figure figure-hero wealth-hero-value">{formatCurrency(heroValue)}</strong>
                <YearLine year={year} includeAccounts={includeAccounts} withoutCrypto={Boolean(cryptoBlock?.included)} />
              </div>
              {aggregate ? <div className="wealth-card-mode">{modeControl}</div> : <div className="wealth-card-split">
                {includeAccounts
                  ? <StackBar label={cryptoPart.length ? "Liquidità, investimenti e cripto" : "Liquidità e investimenti"} legend="share" parts={split} />
                  : portfolios.length > 1 ? <StackBar label="Portafogli" legend="none" thin parts={portfolios.map((portfolio, index) => ({
                    key: portfolio.portfolio_id, label: portfolio.name, value: portfolio.market_value ?? 0, color: portfolioColor(portfolio.color_index ?? index),
                  }))} /> : null}
              </div>}
            </div>
            {aggregate ? <>
              {split.length > 1 ? <StackBar label={includeAccounts ? "Portafogli e liquidità" : "Portafogli"} legend="share" parts={split} /> : null}
              <MeasureStrip boxed={false} className="wealth-card-facts" items={[
                { label: "Carico", value: formatCurrency(totals.cost_basis), detail: "costo delle posizioni aperte" },
                includeAccounts
                  ? { label: "Liquidità dei conti", value: formatCurrency(cash), detail: overview.accounts.map((account) => account.name).join(", ") || "nessun conto collegato" }
                  : { label: "TIR annuo", value: formatPercent(overview.xirr_pct), detail: "dei soli investimenti" },
              ]} />
            </> : <div className="wealth-card-spark"><Spark values={year.values} height={150} area label={year.values.length ? "Andamento da inizio anno" : undefined} /></div>}
          </article>
          <ResultLedger figures={{
            unrealized: totals.unrealized_pnl,
            unrealizedPct: totals.unrealized_pnl_pct,
            costBasis: totals.cost_basis,
            sales: totals.realized_pnl,
            coupons: income.coupons,
            accrued: income.accrued,
            dividends: income.dividends,
            total: totals.total_pnl,
            taxesPaid: totals.taxes_paid,
            taxesPending: totals.taxes_pending,
          }} />
        </div>

        {aggregate ? null : <MeasureStrip items={strip(overview, includeAccounts, year, cryptoBlock)} />}
      </> : <>
        {/* Nel gruppo e nel conto il selettore sta nella card: durante il
            caricamento resta qui, per poter tornare indietro subito. */}
        {aggregate ? <div>{modeControl}</div> : null}
        <PageSkeleton tiles={includeAccounts ? 5 : 3} rows={0} />
      </>}

      <ValueHistoryPanel
        title={includeAccounts ? historyTitle : "Andamento degli investimenti"}
        includeAccounts={includeAccounts}
        fetchHistory={refreshedHistory}
        benchmarks={benchmarks}
        compact
      />

      {overviewCurrent && aggregate ? <div className={portfolios.length && overview.composition ? "wealth-lists wealth-lists-even" : undefined}>
        <PortfolioRows overview={overview} aggregate />
        {portfolios.length && overview.composition ? <CompositionCard composition={overview.composition} stacked /> : null}
      </div> : null}

      {overviewCurrent && !aggregate ? <>
        <div className={includeAccounts && (overview.accounts.length || cryptoBlock) ? "wealth-lists" : undefined}>
          <PortfolioRows overview={overview} />
          {includeAccounts && (overview.accounts.length || cryptoBlock) ? <div className="wealth-side">
            {overview.accounts.length ? <AccountList overview={overview} /> : null}
            {cryptoBlock ? <CryptoCard crypto={cryptoBlock} /> : null}
          </div> : null}
        </div>
        {portfolios.length || cryptoPart.length ? <div className="wealth-bottom">
          <Card title={includeAccounts ? "Dove sta il patrimonio" : "Dove stanno gli investimenti"}>
            <Donut label="Ripartizione" parts={[
              ...(includeAccounts ? [{ key: "cash", label: "Liquidità", value: cash, color: "var(--chart-cash)" }] : []),
              ...portfolios.map((portfolio, index): StackPart => ({ key: portfolio.portfolio_id, label: portfolio.name, value: portfolio.market_value ?? 0, color: portfolioColor(portfolio.color_index ?? index) })),
              ...cryptoPart,
            ]} center={{ value: compactEuro(heroValue), caption: includeAccounts ? "patrimonio" : "investiti" }} />
          </Card>
          {overview.composition ? <CompositionCard composition={overview.composition} /> : null}
        </div> : null}
      </> : null}
    </section>
  );
}

interface YearChange {
  start?: string | null;
  change?: number | null;
  changePct?: number | null;
  flows?: number | null;
  twr?: number | null;
  values: number[];
}

/** La variazione da inizio anno, dalla stessa curva dell'andamento: valore,
 *  percentuale sul valore di partenza, rendimento TWR e i soldi entrati nel
 *  frattempo (acquisti netti, o entrate meno uscite dei conti). */
function useYearChange(fetchHistory: (start?: string) => Promise<PortfolioHistory>, includeAccounts: boolean, accountId?: string): YearChange {
  const [year, setYear] = useState<YearChange>({ values: [] });
  const version = useHistoryVersion();
  useEffect(() => {
    let cancelled = false;
    const today = new Date();
    const start = `${today.getFullYear()}-01-01`;
    const end = todayIsoDate();
    setYear({ values: [] });
    Promise.all([
      fetchHistory(start),
      includeAccounts ? getCashflow({ dateFrom: start, dateTo: end, accountId }).catch(() => null) : Promise.resolve(null),
    ]).then(([history, cashflow]) => {
      if (cancelled) return;
      const points = history.points;
      const first = points[0], last = points[points.length - 1];
      if (!first || !last) { setYear({ values: [] }); return; }
      const change = last.value_eur - first.value_eur;
      setYear({
        start: first.date,
        change,
        changePct: first.value_eur > 0 ? (change / first.value_eur) * 100 : null,
        flows: includeAccounts ? cashflow?.net ?? null : last.net_invested_eur - first.net_invested_eur,
        twr: history.twr_pct,
        values: points.map((point) => point.value_eur),
      });
    }, () => { if (!cancelled) setYear({ values: [] }); });
    return () => { cancelled = true; };
  }, [fetchHistory, includeAccounts, accountId, version]);
  return year;
}

function YearLine({ year, includeAccounts, withoutCrypto = false }: { year: YearChange; includeAccounts: boolean; withoutCrypto?: boolean }) {
  if (year.change == null) return <span className="small muted">&nbsp;</span>;
  // La curva non somma le cripto (sarebbero un salto nel giorno della prima
  // fotografia): la variazione è quella del resto del patrimonio, e lo dice.
  const since = `${year.start && !year.start.endsWith("-01-01") ? `dal ${formatDate(year.start)}` : "da inizio anno"}${withoutCrypto ? " (senza le cripto)" : ""}`;
  return <span className="small muted wealth-year">
    {year.changePct != null ? <DeltaChip value={year.changePct} /> : null} {since} · <SignedFigure value={year.change} />
    {year.flows != null && Math.abs(year.flows) >= 0.005 ? <> di cui <span className="figure">{formatCurrency(year.flows)}</span> {includeAccounts ? "rimasti da entrate e uscite" : "di acquisti netti"}</> : null}
  </span>;
}

function strip(overview: WealthOverview, includeAccounts: boolean, year: YearChange, crypto: WealthCrypto | null): Measure[] {
  const totals = overview.totals;
  const accounts = overview.accounts.length;
  const items: Measure[] = [];
  if (includeAccounts) {
    items.push({
      label: "Valore investimenti",
      value: formatCurrency(totals.market_value ?? (overview.portfolios.length ? null : 0)),
      detail: <>carico {formatCurrency(totals.cost_basis)}</>,
    });
    items.push({ label: "Liquidità", value: formatCurrency(overview.accounts_total_balance), detail: `${accounts} ${accounts === 1 ? "conto" : "conti"}` });
    if (crypto) items.push({
      label: "Cripto",
      value: formatCurrency(crypto.total_eur),
      detail: crypto.included ? plural(crypto.venues_total, "venue", "venue") : "fuori dal totale",
    });
  } else {
    items.push({ label: "Carico degli investimenti", value: formatCurrency(totals.cost_basis), detail: "costo delle posizioni aperte" });
    items.push({
      label: "Portafogli",
      value: formatInteger(overview.portfolios.length),
      detail: `${overview.portfolios.reduce((sum, item) => sum + item.position_count, 0)} posizioni aperte`,
    });
  }
  items.push({ label: "TIR annuo", value: formatPercent(overview.xirr_pct), detail: "dei soli investimenti, ACT/365" });
  items.push({
    label: "TWR da inizio anno",
    value: formatPercent(year.twr),
    detail: year.start ? `dal ${formatDate(year.start)}` : "rendimento degli strumenti",
  });
  return items;
}

function PortfolioRows({ overview, aggregate = false }: { overview: WealthOverview; aggregate?: boolean }) {
  const navigate = useNavigate();
  const total = overview.portfolios.reduce((sum, item) => sum + Math.max(item.market_value ?? 0, 0), 0);
  const count = overview.portfolios.length;
  return <Card title="Portafogli" aside={aggregate
    ? <span>{count} {count === 1 ? "portafoglio" : "portafogli"}</span>
    : <Link className="link-action" to="/portfolios">Vedi tutti</Link>}>
    {overview.portfolios.length ? <div className="table-wrap"><table className="data-table">
      <thead><tr>
        <th>Portafoglio</th><th>Peso</th><th className="num">Controvalore</th><th className="num">Non realizzato</th><th className="num">TIR</th><th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {overview.portfolios.map((portfolio, index) => {
          const weight = total > 0 ? (Math.max(portfolio.market_value ?? 0, 0) / total) * 100 : null;
          return <tr key={portfolio.portfolio_id} className="clickable-row" onClick={(event) => {
            if (!(event.target as HTMLElement).closest("a")) navigate(`/portfolios/real/${portfolio.portfolio_id}`);
          }}>
            <td>
              <div className="name-cell">
                <i className="swatch" style={{ background: portfolioColor(portfolio.color_index ?? index) }} />
                <span>
                  <Link className="row-name" to={`/portfolios/real/${portfolio.portfolio_id}`}>{portfolio.name}</Link>
                  <span className="sub">{[portfolio.account_name, `carico ${formatCurrency(portfolio.cost_basis)}`].filter(Boolean).join(" · ")}
                    {portfolioPricesNote(portfolio.prices_as_of, overview.prices_as_of)}</span>
                </span>
              </div>
            </td>
            <td><div className="weight-cell"><span className="track"><span style={{ width: `${weight ?? 0}%`, background: portfolioColor(portfolio.color_index ?? index) }} /></span><small className="figure">{weight == null ? "n.d." : formatWeight(weight)}</small></div></td>
            <td className="num" data-label="Controvalore">{formatCurrency(portfolio.market_value)}</td>
            <td className="num" data-label="Non realizzato"><SignedFigure value={portfolio.unrealized_pnl} /><span className="sub"><DeltaChip value={portfolio.unrealized_pnl_pct} /></span></td>
            <td className="num" data-label="TIR">{formatPercent(portfolio.xirr_pct)}</td>
            <td className="chev-cell"><Icon name="right" size={14} /></td>
          </tr>;
        })}
      </tbody>
    </table></div> : <p className="empty-state">Nessun portafoglio reale in questa vista.</p>}
  </Card>;
}

/** Il blocco «Cripto»: quanto vale, dove sta, quanto sono vecchi i numeri.
 *  Il dettaglio e gli avvisi stanno nella sezione. */
function CryptoCard({ crypto }: { crypto: WealthCrypto }) {
  const behind = crypto.oldest_balances_day && crypto.balances_day && crypto.oldest_balances_day < crypto.balances_day;
  const unpriced = crypto.assets_total - crypto.assets_priced;
  return <Card title="Cripto" className="wealth-crypto" aside={<Link className="button button-quiet button-small" to="/crypto">Apri la sezione</Link>}>
    <div className="account-list">
      <div className="crypto-line"><i className="dot" style={{ background: "var(--chart-crypto)" }} />Autocustodia<span className="figure">{formatCurrency(crypto.self_custody_eur)}</span></div>
      <div className="crypto-line"><i className="dot" style={{ background: "var(--chart-crypto)", opacity: 0.55 }} />Exchange e piattaforme<span className="figure">{formatCurrency(crypto.platform_eur)}</span></div>
      <div className="account-list-total"><span>{crypto.included ? "Totale" : "Fuori dal totale"}</span><span className="figure">{formatCurrency(crypto.total_eur)}</span></div>
    </div>
    <p className="small muted wealth-crypto-facts">
      {crypto.balances_day ? <>Saldi del {formatDate(crypto.balances_day)}{behind ? <>, uno fermo al {formatDate(crypto.oldest_balances_day)}</> : null}</> : "Nessun saldo"}
      {crypto.prices_at ? <> · prezzi alle {formatTime(crypto.prices_at)}</> : null}
      {unpriced > 0 ? <> · <span className="warn-text">{plural(unpriced, "asset senza prezzo", "asset senza prezzo")}</span></> : null}
      {crypto.alerts ? <> · <Link to="/crypto">{plural(crypto.alerts, "avviso", "avvisi")} nella sezione</Link></> : null}
    </p>
    <p className="small muted wealth-crypto-facts">Non entrano nello zainetto né nella pagina Fiscalità, nel TIR né nel TWR: hanno regole loro.</p>
  </Card>;
}

function AccountList({ overview }: { overview: WealthOverview }) {
  return <Card title="Conti" aside={<Link className="button button-quiet button-small" to="/accounts">Gestisci</Link>}>
    <div className="account-list">
      {overview.accounts.map((account) => <Link key={account.id} to={`/accounts/${account.id}`}>
        <span className="account-icon"><Icon name="bank" /></span>
        <span><strong>{account.name}</strong><span className="sub">{account.linked_portfolio_count ? `${account.linked_portfolio_count} ${account.linked_portfolio_count === 1 ? "portafoglio" : "portafogli"}` : "solo liquidità"}{account.currency !== "EUR" ? ` · ${account.currency}` : ""}</span></span>
        <span className="figure">{formatCurrency(account.balance, account.currency)}</span>
      </Link>)}
      <div className="account-list-total"><span>Totale</span><span className="figure">{formatCurrency(overview.accounts_total_balance)}</span></div>
    </div>
  </Card>;
}

function CompositionCard({ composition, stacked = false }: { composition: NonNullable<WealthOverview["composition"]>; stacked?: boolean }) {
  const [all, setAll] = useState(false);
  const companies = composition.companies.slice(0, all ? 50 : 8);
  return <Card title="Composizione degli investimenti" className="wealth-composition" aside={<span className="pill pill-measured">Sottostanti coperti al <span className="figure">{formatPercent(composition.holdings_coverage_pct, 0)}</span></span>}>
    <div className={stacked ? "composition-cols composition-stacked" : "composition-cols"}>
      <div>
        <span className="label">Per classe di attivo</span>
        <div className="bar-list">
          {composition.by_asset_class.map((item) => <div key={item.asset_class} className="bar-row">
            <span>{item.label}</span><span className="figure">{formatWeight(item.weight_pct)}</span>
            <span className="track"><span style={{ width: `${Math.min(Math.max(item.weight_pct, 0), 100)}%`, background: ASSET_CLASS_COLORS[item.asset_class] ?? "var(--measured)" }} /></span>
          </div>)}
        </div>
      </div>
      <div>
        <span className="label">Prime società</span>
        <table className="data-table data-table-compact">
          <tbody>
            {companies.map((company, index) => <tr key={`${company.name}-${index}`}>
              <td className="num muted">{index + 1}</td>
              <td>{company.name}<span className="sub">{[company.sector, company.country].filter(Boolean).join(" · ") || "n.d."}{company.instrument_count > 1 ? ` · in ${company.instrument_count} fondi` : ""}</span></td>
              <td className="num">{formatPercent(company.weight_pct, 2)}</td>
            </tr>)}
          </tbody>
        </table>
        {composition.companies.length > 8 ? <button type="button" className="link-action" onClick={() => setAll((value) => !value)}>
          {all ? "Mostra le prime 8" : `Mostra le prime ${Math.min(composition.companies.length, 50)} di ${formatInteger(composition.companies.length)}`}
        </button> : null}
      </div>
    </div>
    <details className="fold composition-fold" data-testid="wealth-composition">
      <summary><h3>Paesi, settori e sovrapposizioni</h3><span className="fold-aside">classe di attivo coperta al {formatPercent(composition.asset_class_coverage_pct, 0)}</span></summary>
      <div className="fold-body"><CompositionExposure composition={composition} /></div>
    </details>
  </Card>;
}

/** "104,5 mila €": la cifra al centro della ciambella, dove lo spazio è poco. */
function compactEuro(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return "n.d.";
  return new Intl.NumberFormat("it-IT", { notation: "compact", maximumFractionDigits: 1 }).format(value) + " €";
}

/** I prezzi del portafoglio, solo quando non sono quelli della panoramica: un
 *  portafoglio fermo a una data più vecchia lo dice nella sua riga. */
function portfolioPricesNote(own: PricesAsOf | null | undefined, all: PricesAsOf | null | undefined) {
  if (!own || !all || own.latest_date === all.latest_date) return null;
  return <span className="warn-text"> · prezzi al {formatDate(own.latest_date)}</span>;
}
