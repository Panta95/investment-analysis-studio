import { useEffect, useState } from "react";

import { getMorningstarSession, listInstrumentCards, refreshMorningstarSession, searchInstruments } from "../../api/instruments";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import {
  instrumentLeverage,
  isIsin,
  MAX_LEVERAGE,
  normalizeLeverage,
  normalizeSymbol,
  providerForIdentifier,
  type AnalysisInstrument
} from "../../lib/analysisPreset";
import { errorMessage, formatDate } from "../../lib/format";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { MorningstarSessionInfo, PriceCoverage, SearchResult } from "../../types/market";
import { coverageText, PROVIDER_LABELS, sessionStatusLabel } from "./model";
import type { AnalysisWorkspace } from "./useAnalysisWorkspace";

type Group = "all" | "instruments" | "models" | "real";

/**
 * Aggiungi al confronto: strumenti dell'archivio, modelli e benchmark, i
 * portafogli reali; in fondo, chiusa, la ricerca online e l'inserimento diretto
 * per ciò che non è in archivio.
 */
export function AddPanel({ ws, onClose }: { ws: AnalysisWorkspace; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState<Group>("all");
  const [cards, setCards] = useState<InstrumentCardSummary[]>([]);
  const [cardError, setCardError] = useState("");
  const [cardsLoading, setCardsLoading] = useState(false);
  const [online, setOnline] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [direct, setDirect] = useState("");

  useEffect(() => {
    const handle = window.setTimeout(() => {
      setCardsLoading(true);
      listInstrumentCards({ query: query.trim() || undefined, status: "active", limit: 20, offset: 0 })
        .then((payload) => { setCards(payload.results); setCardError(""); })
        .catch((current) => { setCards([]); setCardError(errorMessage(current)); })
        .finally(() => setCardsLoading(false));
    }, 250);
    return () => window.clearTimeout(handle);
  }, [query]);

  const needle = query.trim().toLocaleLowerCase();
  const portfolios = ws.portfolioOptions.filter((item) => !needle || item.name.toLocaleLowerCase().includes(needle));
  const models = portfolios.filter((item) => item.kind !== "real");
  const real = portfolios.filter((item) => item.kind === "real");
  const inComparison = (cardId: string) => ws.instruments.some((item) => item.cardId === cardId && instrumentLeverage(item) === 1);

  async function runSearch() {
    const text = online.trim();
    if (text.length < 2) return;
    setSearching(true);
    setSearchError("");
    try {
      setResults((await searchInstruments(providerForIdentifier(text), text, 8)).results ?? []);
    } catch (current) {
      setResults([]);
      setSearchError(errorMessage(current));
    } finally {
      setSearching(false);
    }
  }

  function addResult(result: SearchResult) {
    const symbol = result.provider === "morningstar" && isIsin(online) ? normalizeSymbol(online) : result.symbol;
    ws.addInstrument({
      provider: result.provider, symbol, label: result.provider === "yahoo" ? result.symbol : null, displayName: result.display_name, source: "search", itemRange: result.item_range ?? 0,
      secondary: [result.quote_type, result.exchange_name, result.secondary_identifier].filter(Boolean).join(" - "),
    });
  }

  /** Un ISIN non dice quale listing: se ce n'è più d'uno, la scelta è nei risultati. */
  async function addDirect() {
    const symbols = direct.split(",").map((item) => item.trim()).filter(Boolean);
    for (const symbol of symbols) {
      if (!isIsin(symbol)) {
        ws.addInstrument({ provider: providerForIdentifier(symbol), symbol, displayName: normalizeSymbol(symbol), source: "manual" });
        continue;
      }
      const isin = normalizeSymbol(symbol);
      setSearching(true);
      try {
        const listings = (await searchInstruments("morningstar", isin, 10)).results;
        if (listings.length > 1) {
          setOnline(isin);
          setResults(listings);
          setSearchError(`${isin} ha ${listings.length} listing: scegli qui sopra quello giusto (borsa e valuta cambiano i prezzi).`);
          continue;
        }
        const chosen = listings[0];
        ws.addInstrument({
          provider: "morningstar", symbol: isin, displayName: chosen?.display_name ?? isin, source: "manual",
          itemRange: chosen?.item_range ?? 0,
          secondary: chosen ? [chosen.quote_type, chosen.exchange_name].filter(Boolean).join(" - ") : null,
        });
      } catch {
        // Fonte giù: si aggiunge con il primo listing, la ricerca è un aiuto.
        ws.addInstrument({ provider: "morningstar", symbol: isin, displayName: isin, source: "manual" });
      } finally {
        setSearching(false);
      }
    }
    setDirect("");
  }

  const added = <Pill tone="measured">nel confronto</Pill>;
  return <SidePanel title="Aggiungi al confronto" wide focusField onClose={onClose}
    footer={<button type="button" className="button button-primary" onClick={onClose}>Fine</button>}>
    <div className="panel-form">
      <input type="search" aria-label="Cerca strumenti, modelli o portafogli" placeholder="Nome, ISIN, ticker o modello" value={query}
        onChange={(event) => setQuery(event.target.value)} />
      <SegmentedControl small ariaLabel="Che cosa mostrare" value={group} onChange={(value) => setGroup(value as Group)}
        options={[{ value: "all", label: "Tutto" }, { value: "instruments", label: "Strumenti" }, { value: "models", label: "Modelli" }, { value: "real", label: "Portafogli" }]} />
      <div className="add-list" role="region" aria-label="Archivio, modelli e portafogli">
        {group === "all" || group === "instruments" ? <>
          <span className="pick-list-head">Strumenti</span>
          {cardError ? <p className="small warn-text">{cardError}</p> : null}
          {cards.map((card) => <div className="add-row" key={card.id}>
            <span><b>{card.canonical_symbol ?? card.isin ?? card.primary_identifier}</b> <span className="muted">{card.name}</span>
              <span className="sub">{[card.quote_type, card.isin].filter(Boolean).join(" · ")}</span></span>
            {inComparison(card.id) ? added : <button type="button" className="button button-small" aria-label={`Aggiungi ${card.name ?? card.isin}`}
              onClick={() => ws.addCard(card)}><Icon name="plus" size={11} />Aggiungi</button>}
          </div>)}
          {!cardsLoading && !cards.length ? <p className="small muted">Nessuno strumento in archivio{needle ? " con questo nome" : ""}.</p> : null}
        </> : null}
        {group === "all" || group === "models" ? <>
          <span className="pick-list-head">Modelli e benchmark</span>
          {models.map((portfolio) => <div className="add-row" key={portfolio.id}>
            <span><b>{portfolio.name}</b>
              <span className="sub">{portfolio.kind === "benchmark" ? "Benchmark" : "Modello"} · {portfolio.position_count} posizioni</span></span>
            {ws.selectedPortfolioIds.includes(portfolio.id) ? added : <button type="button" className="button button-small" aria-label={`Aggiungi ${portfolio.name}`}
              onClick={() => ws.togglePortfolio(portfolio.id)}><Icon name="plus" size={11} />Aggiungi</button>}
          </div>)}
          {!models.length ? <p className="small muted">Nessun modello{needle ? " con questo nome" : ""}: si creano in Modelli.</p> : null}
        </> : null}
        {group === "all" || group === "real" ? <>
          <span className="pick-list-head">I tuoi portafogli</span>
          {real.map((portfolio) => <div className="add-row" key={portfolio.id}>
            <span><b>{portfolio.name}</b><span className="sub">Portafoglio reale · rendimento TWR dalla prima operazione</span></span>
            {ws.selectedPortfolioIds.includes(portfolio.id) ? added : <button type="button" className="button button-small" aria-label={`Aggiungi ${portfolio.name}`}
              onClick={() => ws.togglePortfolio(portfolio.id)}><Icon name="plus" size={11} />Aggiungi</button>}
          </div>)}
          {!real.length ? <p className="small muted">Nessun portafoglio reale{needle ? " con questo nome" : ""}.</p> : null}
        </> : null}
      </div>
      <details className="fold card add-elsewhere">
        <summary><h3>Non è in archivio</h3><span className="fold-aside">CERCA ONLINE O SCRIVI IL CODICE</span></summary>
        <div className="fold-body panel-form">
          <div className="search-row">
            <input type="search" aria-label="Cerca online" placeholder="ISIN o ticker" value={online} onChange={(event) => setOnline(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void runSearch(); } }} />
            <button type="button" className="button" disabled={searching || online.trim().length < 2} onClick={() => void runSearch()}>{searching ? "Ricerca…" : "Cerca"}</button>
          </div>
          {online.trim() ? <small className="muted">Fonte: {PROVIDER_LABELS[providerForIdentifier(online)]}</small> : null}
          {searchError ? <small className="warn-text">{searchError}</small> : null}
          {results.map((result) => <div className="add-row" key={`${result.provider}-${result.symbol}-${result.item_range ?? 0}`}>
            <span><b>{result.provider === "morningstar" && isIsin(online) ? normalizeSymbol(online) : result.symbol}</b> <span className="muted">{result.display_name}</span>
              <span className="sub">{[PROVIDER_LABELS[result.provider], result.quote_type, result.exchange_name, result.currency].filter(Boolean).join(" · ")}</span></span>
            <button type="button" className="button button-small" onClick={() => addResult(result)}><Icon name="plus" size={11} />Aggiungi</button>
          </div>)}
          <label className="field-stack">Inserimento diretto
            <span className="search-row">
              <input value={direct} placeholder="Ticker Yahoo o ISIN Morningstar, separati da virgola" onChange={(event) => setDirect(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void addDirect(); } }} />
              <button type="button" className="button" disabled={!direct.trim() || searching} onClick={() => void addDirect()}>Aggiungi</button>
            </span>
            <small>Entrano solo in questo confronto, senza creare una scheda.</small>
          </label>
        </div>
      </details>
    </div>
  </SidePanel>;
}

/** La fonte da cui l'analisi legge la voce: per una scheda quella scelta fra le sue
 *  fonti (la serie più lunga fra le aggiornate), che può non essere Morningstar. */
function sourceLabel(instrument: AnalysisInstrument, coverage: PriceCoverage | undefined): string {
  if (!instrument.cardId) return PROVIDER_LABELS[instrument.provider];
  const provider = coverage?.row_count ? coverage.provider : instrument.provider;
  const name = provider === "manual" ? "Prezzi manuali" : PROVIDER_LABELS[provider];
  return `${name} · dalla scheda`;
}

/**
 * Copertura e fonti: per ogni voce la fonte, i prezzi in cache e l'aggiornamento
 * (una voce o tutte); per l'amministratore la sessione Morningstar.
 */
export function CoveragePanel({ ws, focus, onClose }: { ws: AnalysisWorkspace; focus?: string; onClose: () => void }) {
  const [session, setSession] = useState<MorningstarSessionInfo | null>(null);
  const [sessionBusy, setSessionBusy] = useState(false);
  const [sessionError, setSessionError] = useState("");
  useEffect(() => { getMorningstarSession().then(setSession, () => setSession(null)); }, []);
  const { analysis } = ws;
  const lastOf = (item: AnalysisInstrument) => analysis?.instruments.find((summary) => summary.symbol === item.symbol)?.last_date;

  async function renew() {
    setSessionBusy(true);
    setSessionError("");
    try { setSession(await refreshMorningstarSession()); }
    catch (current) { setSessionError(errorMessage(current)); }
    finally { setSessionBusy(false); }
  }

  return <SidePanel title="Copertura e fonti" wide onClose={onClose}>
    <div className="panel-form">
      <div className="table-wrap">
        <table className="data-table data-table-compact">
          <thead><tr><th>Voce</th><th>Fonte</th><th>Prezzi in cache</th><th /></tr></thead>
          <tbody>
            {ws.instruments.map((instrument) => <tr key={instrument.id} className={focus === instrument.id ? "is-open" : undefined}>
              <td><b>{instrument.symbol}</b>{instrumentLeverage(instrument) !== 1 ? ` ×${instrumentLeverage(instrument)}` : ""}<span className="sub">{instrument.displayName}</span></td>
              <td className="small">{sourceLabel(instrument, ws.coverageById[instrument.id])}</td>
              <td className="small">{coverageText(ws.coverageById[instrument.id])}
                {lastOf(instrument) ? <span className="sub">nel confronto fino al {formatDate(lastOf(instrument))}</span> : null}</td>
              <td className="num"><button type="button" className="icon-button" aria-label={`Aggiorna i prezzi di ${instrument.symbol}`} title="Aggiorna i prezzi"
                disabled={ws.refreshingId === instrument.id || ws.refresh.running} onClick={() => void ws.refreshOneInstrument(instrument)}><Icon name="refresh" /></button></td>
            </tr>)}
            {ws.selection.filter((item) => !item.instrument).map((item) => <tr key={item.id}>
              <td><b>{item.title}</b></td>
              <td className="small">{item.kind === "real" ? "dalle sue operazioni" : `dalle sue ${item.portfolio?.position_count ?? ""} posizioni`}</td>
              <td className="small">{analysis?.instruments.find((summary) => summary.portfolio_id === item.id)
                ? `${formatDate(analysis.instruments.find((summary) => summary.portfolio_id === item.id)!.first_date)} – ${formatDate(analysis.instruments.find((summary) => summary.portfolio_id === item.id)!.last_date)}`
                : "si aggiorna con le sue posizioni"}</td>
              <td />
            </tr>)}
          </tbody>
        </table>
      </div>
      {ws.priceRefreshMessage ? <p className="small" role="status">{ws.priceRefreshMessage}</p> : null}
      <p className="small muted">La base comune è la prima data che hanno tutte le voci. Un prezzo mancante in un giorno si salta, non si inventa.</p>
      <div className="panel-form-actions">
        <button type="button" className="button" disabled={ws.refresh.running || ws.empty} onClick={() => void ws.refreshPriceCache()}>
          <Icon name="refresh" />{ws.refresh.running ? "Aggiornamento in corso…" : "Aggiorna tutti i prezzi"}</button>
      </div>
      {ws.isAdmin ? <section className="card">
        <div className="card-head"><h2>Sessione Morningstar</h2>
          <div className="card-aside">{session ? <Pill tone={session.status === "ok" || session.status === "refreshed" ? "measured" : "estimate"}>{sessionStatusLabel(session.status)}</Pill> : null}</div></div>
        <p className="small muted">Serve per i fondi e gli ETF letti da Morningstar. Il rinnovo apre il browser sul server: serve solo se i download Morningstar falliscono.
          {session?.age_hours != null ? ` Età ${session.age_hours} ore su ${session.max_age_hours}.` : ""}</p>
        {sessionError ? <p className="small warn-text">{sessionError}</p> : null}
        <button type="button" className="button button-small" disabled={sessionBusy} onClick={() => void renew()}>{sessionBusy ? "Apro il browser…" : "Rinnova sessione"}</button>
      </section> : null}
    </div>
  </SidePanel>;
}

/** Salva la selezione con un nome: un nome che c'è già la sostituisce. */
export function SavePanel({ ws, initialName, onClose }: { ws: AnalysisWorkspace; initialName: string; onClose: () => void }) {
  const [name, setName] = useState(initialName);
  const exists = ws.saved.some((item) => item.preset.name === name.trim());
  const save = async () => { if (name.trim() && await ws.saveAs(name)) onClose(); };
  return <SidePanel title="Salva l'analisi" focusField onClose={onClose} footer={<>
    <button type="button" className="button button-primary" disabled={!name.trim()} onClick={() => void save()}>{exists ? "Sostituisci" : "Salva analisi"}</button>
    <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
  </>}>
    <form className="panel-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <label className="field-stack">Nome dell'analisi<input value={name} maxLength={160} onChange={(event) => setName(event.target.value)} />
        {exists ? <small className="warn-text">C'è già un'analisi con questo nome: salvando la sostituisci.</small> : null}</label>
      <p className="small muted">Si ricordano le voci, il periodo, la valuta, i parametri e le voci nascoste nei grafici.</p>
    </form>
  </SidePanel>;
}

/** La leva di una voce: il rendimento di ogni giorno moltiplicato, senza costo del finanziamento. */
export function LeveragePanel({ ws, instrument, onClose }: { ws: AnalysisWorkspace; instrument: AnalysisInstrument; onClose: () => void }) {
  const [draft, setDraft] = useState(String(instrumentLeverage(instrument)).replace(".", ","));
  const [problem, setProblem] = useState("");
  const value = normalizeLeverage(draft.replace(",", "."));
  const apply = () => {
    if (value == null) return;
    const refused = ws.setInstrumentLeverage(instrument.id, value);
    if (refused) setProblem(refused);
    else onClose();
  };
  return <SidePanel title={`Leva di ${instrument.symbol}`} focusField onClose={onClose} footer={<>
    <button type="button" className="button button-primary" disabled={value == null} onClick={apply}>Applica</button>
    <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
  </>}>
    <form className="panel-form" onSubmit={(event) => { event.preventDefault(); apply(); }}>
      <label className="field-stack">Leva
        <input inputMode="decimal" value={draft} onChange={(event) => { setDraft(event.target.value); setProblem(""); }} />
        <small>Da 0,1 a {MAX_LEVERAGE}. Il rendimento di ogni giorno è moltiplicato per la leva, ribilanciata ogni giorno come un ETF a leva, senza il costo del finanziamento.</small>
        {problem ? <small className="warn-text">{problem}</small> : null}
      </label>
    </form>
  </SidePanel>;
}
