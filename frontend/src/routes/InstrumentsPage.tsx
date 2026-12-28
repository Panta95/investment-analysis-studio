import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { getInstrumentOverview, updateInstrumentCard } from "../api/instruments";
import { listPortfolios } from "../api/portfolios";
import { useAuth } from "../auth/AuthContext";
import { CardDeletionDialog } from "../components/CardLifecycle";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import SegmentedControl from "../components/SegmentedControl";
import { portfolioColor } from "../components/WealthView";
import { DeltaChip, SignedFigure } from "../components/ui/Figure";
import Icon from "../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../components/ui/Layout";
import { MoreMenu, type MenuItem } from "../components/ui/Menu";
import { Pill } from "../components/ui/Pill";
import Spark from "../components/ui/Spark";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { errorMessage, formatDate, plural } from "../lib/format";
import { priceSourceLabel, providerName } from "../lib/priceTime";
import type { InstrumentCardOverviewItem, InstrumentCardOverviewResponse } from "../types/instrument";
import type { PortfolioSummary } from "../types/portfolio";
import {
  checkLabel, marketLabel, priceText, priceWhen, typeTag, TYPE_GROUPS, usageOf, type UseFilter
} from "./instruments/model";

type StatusFilter = "active" | "archived" | "all";

/**
 * Strumenti: tutte le schede condivise, raggruppate per tipo, con prezzo, giorno,
 * un anno e dove le usi. I filtri agiscono subito e lavorano nel browser: le
 * schede sono qualche decina, e l'elenco arriva intero con i prezzi già letti
 * dalla cache (/api/cards/overview).
 */
export default function InstrumentsPage() {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { isAdmin } = useAuth();
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState<InstrumentCardOverviewResponse | null>(null);
  const [portfolios, setPortfolios] = useState<PortfolioSummary[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [deleting, setDeleting] = useState<InstrumentCardOverviewItem | null>(null);
  const [query, setQuery] = useState(params.get("q") ?? "");
  const type = params.get("type") ?? "all";
  const use = (params.get("use") ?? "all") as UseFilter;
  const status = (params.get("status") ?? "active") as StatusFilter;
  const onlyChecks = params.get("check") === "1";
  const sequence = useRef(0);
  // Il menu ⋯ da cui si è aperta l'eliminazione: alla chiusura il focus torna lì.
  const deleteOpener = useRef<HTMLElement | null>(null);

  useHistoryRefresh(() => { void load(); });
  useEffect(() => { void load(); }, []);

  async function load() {
    const ticket = ++sequence.current;
    try {
      const [overview, owned] = await Promise.all([getInstrumentOverview(), listPortfolios("real").catch(() => null)]);
      if (ticket !== sequence.current) return;
      setData(overview);
      setPortfolios(owned?.results ?? []);
      setError("");
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }

  function setFilter(key: string, value: string, fallback: string) {
    const next = new URLSearchParams(params);
    if (value === fallback) next.delete(key); else next.set(key, value);
    setParams(next, { replace: true });
  }

  // La ricerca scrive nell'indirizzo poco dopo l'ultima lettera, come i movimenti.
  useEffect(() => {
    const timer = window.setTimeout(() => setFilter("q", query.trim(), ""), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  const colors = useMemo(() => new Map(portfolios.map((portfolio, index) => [portfolio.id, portfolioColor(index)])), [portfolios]);

  // Dopo la chiusura del dialogo (modale: prima il resto della pagina è inerte).
  useEffect(() => {
    if (deleting || !deleteOpener.current) return;
    deleteOpener.current.focus();
    deleteOpener.current = null;
  }, [deleting]);

  async function toggleArchive(card: InstrumentCardOverviewItem) {
    const archived = card.status === "archived";
    const confirmed = await confirm({
      title: archived ? "Ripristina scheda" : "Archivia scheda",
      message: archived
        ? `La scheda "${card.name}" torna nell'elenco delle attive.`
        : `La scheda "${card.name}" sparisce dall'elenco; portafogli e modelli continuano a usarla.`,
      confirmLabel: archived ? "Ripristina" : "Archivia"
    });
    if (!confirmed) return;
    setError("");
    try {
      await updateInstrumentCard(card.id, { status: archived ? "active" : "archived" });
      setMessage(archived ? `"${card.name}" ripristinata.` : `"${card.name}" archiviata.`);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  if (!data) {
    return <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={8} />}
    </main>;
  }

  const cards = data.results;
  const active = cards.filter((card) => card.status !== "archived");
  const archivedCount = cards.length - active.length;
  const usages = new Map(cards.map((card) => [card.id, usageOf(card)]));
  const inPortfolios = active.filter((card) => usages.get(card.id)!.kind === "pf");
  const portfolioIds = new Set(inPortfolios.flatMap((card) => usages.get(card.id)!.portfolios.map((item) => item.id)));
  const otherUse = active.filter((card) => usages.get(card.id)!.kind === "other");
  const toCheck = active.filter((card) => card.market.checks.length);

  const needle = (params.get("q") ?? "").toLowerCase();
  const base = cards.filter((card) => {
    if (status !== "all" && (status === "archived") !== (card.status === "archived")) return false;
    if (use !== "all" && usages.get(card.id)!.kind !== use) return false;
    if (onlyChecks && !card.market.checks.length) return false;
    if (!needle) return true;
    return [card.name, card.canonical_symbol, card.yahoo_symbol, card.isin, card.exchange, card.issuer]
      .some((value) => value && String(value).toLowerCase().includes(needle));
  });
  const visible = base.filter((card) => type === "all" || TYPE_GROUPS.find((group) => group.key === type)?.types.includes(card.instrument_type));
  const filtered = Boolean(needle) || type !== "all" || use !== "all" || status !== "active" || onlyChecks;
  const pricesAt = data.prices_date
    ? `${formatDate(data.prices_date).slice(0, 5)}${data.prices_time ? ` ${new Date(data.prices_time).toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}` : ""}`
    : null;

  function resetFilters() {
    setQuery("");
    setParams(new URLSearchParams(), { replace: true });
  }

  function openDeletion(card: InstrumentCardOverviewItem) {
    const item = document.activeElement as HTMLElement | null;
    deleteOpener.current = item?.closest(".popover-root")?.querySelector<HTMLElement>("button[aria-haspopup]") ?? null;
    setDeleting(card);
  }


  function rowMenu(card: InstrumentCardOverviewItem): MenuItem[] {
    const archived = card.status === "archived";
    const tradable = card.instrument_type !== "index";
    return [
      { label: "Apri la scheda", icon: "right", to: `/instruments/${card.id}` },
      { label: "Aggiungi ad analisi", icon: "chart", to: `/analysis?card=${encodeURIComponent(card.id)}` },
      ...(tradable ? portfolios.map((portfolio, index): MenuItem => ({
        label: `Registra operazione · ${portfolio.name}`, icon: index ? undefined : "plus", separated: index === 0,
        to: `/portfolios/real/${portfolio.id}?tab=transactions&card=${encodeURIComponent(card.id)}`
      })) : []),
      ...(isAdmin ? [
        { label: archived ? "Ripristina scheda" : "Archivia scheda", separated: true, onSelect: () => void toggleArchive(card) },
        { label: "Elimina scheda", danger: true, onSelect: () => openDeletion(card) },
      ] : [])
    ];
  }

  return (
    <main className="workspace-page">
      {deleting && <CardDeletionDialog card={deleting} onClose={() => setDeleting(null)} onDeleted={() => { setDeleting(null); setMessage("Scheda eliminata."); void load(); }} />}
      <section className="page-section instruments-page">
        <div className="page-band full-bleed">
          <PageHead
            title="Strumenti"
            help={<GuideHelp topic="strumenti" />}
            meta={<>
              <span>Schede condivise fra tutti gli utenti</span>
              <span>le modifiche spettano all'amministratore</span>
              {pricesAt ? <span>prezzi al <b className="figure">{pricesAt}</b></span> : null}
            </>}
            actions={isAdmin ? <Link className="button button-primary" to="/instruments/new"><Icon name="plus" />Nuovo strumento</Link> : null}
          />
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {message ? <div className="status-banner">{message}</div> : null}

        <MeasureStrip items={[
          { label: "Schede", value: active.length, detail: archivedCount ? `più ${plural(archivedCount, "archiviata", "archiviate")}` : "nessuna archiviata" },
          { label: "Nei tuoi portafogli", value: inPortfolios.length, detail: `su ${plural(portfolioIds.size, "portafoglio", "portafogli")}` },
          { label: "Solo in modelli e analisi", value: otherUse.length, detail: "benchmark compresi" },
          {
            label: "Da controllare",
            value: <button type="button" className={`measure-toggle${toCheck.length ? " warn-text" : ""}`} aria-pressed={onlyChecks}
              onClick={() => setFilter("check", onlyChecks ? "0" : "1", "0")}>
              {toCheck.length}<span className="sr-only"> schede da controllare: {onlyChecks ? "mostra tutte" : "mostra solo queste"}</span>
            </button>,
            detail: "prezzi fermi o sospetti, composizioni vecchie"
          },
        ]} />

        <Card>
          <div className="instrument-filters" role="search" aria-label="Filtri degli strumenti">
            <label className="field-stack compact-field instrument-search">
              <span>Cerca</span>
              <input type="search" maxLength={160} placeholder="Nome, ticker, ISIN o emittente" value={query} onChange={(event) => setQuery(event.target.value)} />
            </label>
            <div className="field-stack compact-field">
              <span>Tipo</span>
              <SegmentedControl ariaLabel="Tipo di strumento" value={type} onChange={(value) => setFilter("type", value, "all")}
                options={[
                  { value: "all", label: <>Tutti <span className="tab-count">{base.length}</span></> },
                  ...TYPE_GROUPS.map((group) => ({
                    value: group.key,
                    label: <>{group.short} <span className="tab-count">{base.filter((card) => group.types.includes(card.instrument_type)).length}</span></>
                  }))
                ]} />
            </div>
            <label className="field-stack compact-field">
              <span>Uso</span>
              <select value={use} onChange={(event) => setFilter("use", event.target.value, "all")}>
                <option value="all">Tutti</option>
                <option value="pf">Nei miei portafogli</option>
                <option value="other">Solo in modelli e analisi</option>
                <option value="none">Non usati da me</option>
              </select>
            </label>
            <label className="field-stack compact-field">
              <span>Stato</span>
              <select value={status} onChange={(event) => setFilter("status", event.target.value, "active")}>
                <option value="active">Attive</option>
                <option value="archived">Archiviate</option>
                <option value="all">Tutte</option>
              </select>
            </label>
          </div>
          {onlyChecks ? <div className="filter-chips">
            <button type="button" className="filter-chip" onClick={() => setFilter("check", "0", "0")}>Solo da controllare <Icon name="close" size={12} /></button>
          </div> : null}

          <div className="table-wrap"><table className="data-table instruments-table">
            <thead><tr>
              <th>Strumento</th><th>Mercato</th><th className="num">Prezzo</th><th className="num">Oggi</th>
              <th className="num">Un anno</th><th>Dove lo usi</th><th>Da controllare</th><th aria-label="Azioni" />
            </tr></thead>
            <tbody>
              {TYPE_GROUPS.map((group) => {
                const rows = visible.filter((card) => group.types.includes(card.instrument_type))
                  .sort((left, right) => (left.name ?? "").localeCompare(right.name ?? "", "it"));
                if (!rows.length) return null;
                return <Fragment key={group.key}>
                  <tr className="group-row"><td colSpan={8}>{group.label}<span className="group-count"> · {rows.length}</span></td></tr>
                  {rows.map((card) => <InstrumentRow key={card.id} card={card} newest={data.prices_date}
                    usage={usages.get(card.id)!} colors={colors} menu={rowMenu(card)}
                    onOpen={() => navigate(`/instruments/${card.id}`)} />)}
                </Fragment>;
              })}
              {!visible.length ? <tr><td colSpan={8}><p className="empty-state">
                {cards.length ? <>Nessuno strumento con questi filtri. {filtered ? <button type="button" className="link-action" onClick={resetFilters}>Azzera i filtri</button> : null}</>
                  : <>Nessuna scheda salvata.{isAdmin ? <> <Link to="/instruments/new">Crea la prima</Link>.</> : null}</>}
              </p></td></tr> : null}
            </tbody>
          </table></div>
          <p className="table-foot">{visible.length} di {plural(cards.length, "scheda", "schede")} · ordinate per tipo e nome</p>
        </Card>
      </section>
    </main>
  );
}

function InstrumentRow({ card, newest, usage, colors, menu, onOpen }: {
  card: InstrumentCardOverviewItem;
  newest: string | null;
  usage: ReturnType<typeof usageOf>;
  colors: Map<string, string>;
  menu: MenuItem[];
  onOpen: () => void;
}) {
  const { market } = card;
  const stale = market.checks.some((check) => check.kind === "stale_price");
  const code = [card.canonical_symbol || card.yahoo_symbol, card.isin].filter(Boolean)
    .filter((value, index, all) => all.indexOf(value) === index).join(" · ");
  return <tr className="clickable-row" onClick={(event) => {
    if (!(event.target as HTMLElement).closest("a, button, .popover")) onOpen();
  }}>
    <td>
      <Link className="row-name" to={`/instruments/${card.id}`}>{card.name}</Link>
      <div className="sub"><span className="type-tag">{typeTag(card)}</span>{code}</div>
    </td>
    <td>{marketLabel(card)}<div className="sub">{card.currency ?? ""}</div></td>
    <td className="num">
      <span className="figure">{priceText(card)}</span>
      <div className="sub figure" title={market.price_date ? priceSourceLabel(market.kind, market.source, market.is_live) : undefined}>
        {priceWhen(market, newest)}{market.price_date && market.source ? ` · ${market.kind === "nav" ? "NAV " : ""}${providerName(market.source)}` : ""}</div>
    </td>
    <td className="num">{market.day_change_pct != null && !stale ? <DeltaChip value={market.day_change_pct} /> : <span className="muted">—</span>}</td>
    <td className="num">
      <span className="year-cell">
        {market.spark && market.spark.length > 1 ? <Spark values={market.spark} height={22} /> : null}
        <SignedFigure value={market.one_year_pct} kind="percent" decimals={1} />
      </span>
    </td>
    <td className="use-cell">
      {usage.portfolios.length || usage.others.length ? <>
        {usage.portfolios.map((portfolio) => <span key={portfolio.id} className="use-portfolio">
          <i className="legend-dot" style={{ background: colors.get(portfolio.id) ?? "var(--muted)" }} />{portfolio.name}
          {portfolio.closed ? <span className="muted">, posizione chiusa</span> : null}
        </span>)}
        {usage.others.length ? <span className="muted">{usage.others.join(" · ")}</span> : null}
      </> : <span className="muted">—</span>}
    </td>
    <td>{market.checks.slice(0, 1).map((check) => <Pill key={check.kind} tone="estimate" title={check.kind === "suspect_prices" ? "Nell'ultimo anno; la scheda li mostra tutti" : undefined}>{checkLabel(check)}</Pill>)}
      {market.checks.length > 1 ? <span className="sub-inline muted"> e altre {market.checks.length - 1}</span> : null}
      {card.status === "archived" ? <Pill tone="neutral">archiviata</Pill> : null}</td>
    <td className="row-menu-cell"><span className="row-end">
      <MoreMenu label={`Azioni · ${card.name}`} items={menu} />
      <Icon name="right" />
    </span></td>
  </tr>;
}
