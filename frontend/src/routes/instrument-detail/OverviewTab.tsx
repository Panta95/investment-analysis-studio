import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { getHoldingSnapshot, savePrivateCardNote } from "../../api/instruments";
import { getCardTradeHistory } from "../../api/portfolios";
import type { CardUsageData } from "../../components/CardLifecycle";
import { DeltaChip, SignedFigure } from "../../components/ui/Figure";
import { Card } from "../../components/ui/Layout";
import { ACCRUED_HINT, accruedLabel, splitIncome } from "../../components/ui/ResultLedger";
import { ASSET_CLASS_COLORS, assetAllocationItems } from "../../lib/assetAllocation";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatPercent, formatWeight, plural } from "../../lib/format";
import { categoryLabel } from "../../lib/organization";
import { checkedLabel, priceSourceLabel } from "../../lib/priceTime";
import { bondIssuerTypeLabel, couponFrequencyLabel, quotationModeLabel, totalReturnLabel } from "../../lib/labels";
import type { CardMarket, CardPosition, HoldingSnapshot, InstrumentCardDetail } from "../../types/instrument";
import { marketLabel } from "../instruments/model";

type View = "overview" | "composition" | "prices" | "tax" | "details";

const isFund = (card: InstrumentCardDetail) => card.instrument_type === "etf" || card.instrument_type === "fund";

/** "fra 6 anni e 10 mesi": il tempo che manca a una data, a mesi interi. */
function timeTo(day: string): string {
  const today = new Date();
  const target = new Date(`${day}T00:00:00`);
  let months = (target.getFullYear() - today.getFullYear()) * 12 + target.getMonth() - today.getMonth();
  if (target.getDate() < today.getDate()) months -= 1;
  if (months < 1) return "entro un mese";
  const years = Math.floor(months / 12);
  const rest = months % 12;
  const parts = [years ? plural(years, "anno", "anni") : "", rest ? plural(rest, "mese", "mesi") : ""].filter(Boolean);
  return `fra ${parts.join(" e ")}`;
}

function percentOf(fraction: number | null | undefined, decimals = 2) {
  return fraction == null ? "n.d." : formatPercent(fraction * 100, decimals);
}

/** Il prezzo nell'unità della scheda: per 100 di nominale, in punti o in valuta. */
function priceIn(card: InstrumentCardDetail, value: number | null | undefined, decimals = 2): string {
  if (value == null) return "—";
  if (card.instrument_type === "bond") return formatNumber(value, decimals);
  if (card.instrument_type === "index") return `${formatNumber(value, decimals)} pt`;
  return formatCurrency(value, card.currency || "EUR");
}

/**
 * La Panoramica di una scheda: quotazione e rendimenti accanto alla tua
 * posizione, il grafico a tutta larghezza, poi caratteristiche, composizione (o
 * cedole), dove la usi e la tua nota.
 */
export default function OverviewTab({ card, market, position, chart, onView, note, onNoteSaved }: {
  card: InstrumentCardDetail;
  market: CardMarket | null;
  position: CardPosition | null;
  chart: React.ReactNode;
  onView: (view: View) => void;
  note: string;
  onNoteSaved: (note: string) => void;
}) {
  const bond = card.instrument_type === "bond";
  return <div className="instrument-overview">
    <div className="overview-top">
      <QuoteCard card={card} market={market} />
      <PositionCard card={card} position={position} />
    </div>
    {chart}
    <div className="grid-2">
      <CharacteristicsCard card={card} onView={onView} />
      {isFund(card) ? <CompositionBrief card={card} onView={onView} />
        : bond && market?.bond ? <CouponsCard market={market} position={position} /> : null}
    </div>
    <div className="grid-2">
      <UsesCard usage={card.usage ?? null} position={position} />
      <NoteCard cardId={card.id} note={note} onSaved={onNoteSaved} />
    </div>
  </div>;
}

function QuoteCard({ card, market }: { card: InstrumentCardDetail; market: CardMarket | null }) {
  const bond = card.instrument_type === "bond";
  const quotedAt = market?.is_live && market.quoted_at ? new Date(market.quoted_at) : null;
  const when = market?.price_date
    ? `al ${formatDate(market.price_date)}${quotedAt && !Number.isNaN(quotedAt.getTime()) ? ` ${quotedAt.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}` : ""}`
    : "nessun prezzo salvato";
  const returns = market?.returns ?? {};
  const risk = market?.risk;
  const info = market?.bond;
  const label = [marketLabel(card), bond ? (card.quotation_mode === "dirty" ? "tel quel" : "corso secco") : null].filter(Boolean).join(", ");
  // Il NAV di un fondo non è un prezzo di borsa: il titolo lo dice, la riga sotto
  // il prezzo dice tipo e fonte, l'angolo quando l'app l'ha controllato.
  const kind = market?.kind ?? null;
  const source = market?.price_date ? priceSourceLabel(kind, market.source, market.is_live) : "";
  const checked = checkedLabel(market?.checked_at);
  return <Card className="quote-card" title={<span className="label">{kind === "nav" ? "NAV del fondo" : "Quotazione"} · {label}</span>}
    aside={<span title={checked ? `${kind === "quote" ? "Letto" : "Controllato"} ${checked}` : undefined}>{when}{checked ? ` · ${kind === "quote" ? "letto" : "controllato"} ${checked}` : ""}</span>}>
    <div className="quote-hero">
      <span className="figure figure-hero">{priceIn(card, market?.price)}</span>
      {market?.day_change_pct != null ? <DeltaChip value={market.day_change_pct} /> : null}
      <span className="muted">{bond ? "per 100 di nominale · " : ""}{source || (market?.is_live ? "oggi" : "ultima chiusura")}</span>
    </div>
    {bond && info ? <dl className="quote-tiles">
      <div><dt className="label">Rendimento a scadenza</dt><dd className="figure">{percentOf(info.gross_yield)}</dd><dd className="small muted">lordo, annuo</dd></div>
      <div><dt className="label">Al netto</dt><dd className="figure">{percentOf(info.net_yield)}</dd><dd className="small muted">{info.tax_rate != null ? `imposta ${formatPercent(info.tax_rate, 1)}` : "profilo fiscale da scegliere"}</dd></div>
      <div><dt className="label">Rateo maturato</dt><dd className="figure">{formatNumber(info.accrued, 3)}</dd><dd className="small muted">per 100, lordo</dd></div>
      <div><dt className="label">Scadenza</dt><dd className="figure">{info.maturity_date ? formatDate(info.maturity_date) : "n.d."}</dd><dd className="small muted">{info.maturity_date ? timeTo(info.maturity_date) : ""}</dd></div>
    </dl> : null}
    <dl className="quote-tiles">
      {([["1 mese", "1m"], ["Da inizio anno", "ytd"], ["1 anno", "1y"], ["3 anni", "3y"], ["5 anni", "5y"]] as const)
        .filter(([, key]) => !(bond && key === "5y"))
        .map(([title, key]) => <div key={key}>
          <dt className="label">{title}</dt>
          <dd><SignedFigure value={returns[key] ?? null} kind="percent" decimals={1} /></dd>
          {key === "3y" || key === "5y" ? <dd className="small muted">annuo</dd> : null}
        </div>)}
    </dl>
    {risk ? <p className="quote-risk small">
      <span>Volatilità 1 anno <b className="figure">{risk.volatility_pct == null ? "n.d." : formatPercent(risk.volatility_pct, 1)}</b></span>
      <span>Massimo ribasso 1 anno <b className="figure">{risk.max_drawdown_pct == null ? "n.d." : formatPercent(risk.max_drawdown_pct, 1)}</b></span>
      <span>Minimo e massimo 52 settimane <b className="figure">{risk.low == null ? "n.d." : `${formatNumber(risk.low, 2)} – ${formatNumber(risk.high, 2)}`}</b></span>
    </p> : null}
  </Card>;
}

function PositionCard({ card, position }: { card: InstrumentCardDetail; position: CardPosition | null }) {
  const bond = card.instrument_type === "bond";
  // Il confronto con un PAC regolare viene dal grafico degli acquisti su tutto lo
  // storico: quanto il tuo prezzo medio sta sotto la media delle quotazioni fra
  // il primo e l'ultimo acquisto (servono almeno due acquisti).
  const [edge, setEdge] = useState<number | null>(null);
  useEffect(() => {
    if (!position?.held) return;
    let current = true;
    getCardTradeHistory(card.id).then((timing) => { if (current) setEdge(timing.summary.timing_edge_pct ?? null); }).catch(() => undefined);
    return () => { current = false; };
  }, [card.id, position?.held]);
  const where = position?.portfolios.filter((item) => item.open).map((item) => item.portfolio_name).join(", ");
  if (!position || !position.traded) {
    return <Card className="position-card" title={<span className="label">La tua posizione</span>}>
      <p className="empty-state">{position ? "Non hai operazioni su questo strumento in nessun portafoglio." : "Carico la posizione…"}</p>
      {position && card.instrument_type !== "index" ? <p className="small muted">Con "Registra operazione" in alto scegli il portafoglio e apri il modulo con lo strumento già scelto.</p> : null}
    </Card>;
  }
  const total = position.total;
  const { coupons, accrued, dividends, couponsNet } = splitIncome(total);
  const realized = Math.round((total.realized_pnl + couponsNet + dividends) * 100) / 100;
  const result = total.unrealized_pnl == null ? null : Math.round((total.unrealized_pnl + realized) * 100) / 100;
  const tone = total.unrealized_pnl == null ? "neutral" : total.unrealized_pnl >= 0 ? "gain" : "loss";
  const quiet = !total.realized_pnl && !coupons && !accrued && !dividends;
  return <Card className="position-card" title={<span className="label">La tua posizione{where ? ` · ${where}` : position.held ? "" : " · chiusa"}</span>}>
    <div className="position-grid">
      <div className={`ledger-unrealized ledger-${tone}`}>
        <span className="small muted">Non realizzato</span>
        <div className="ledger-line">
          <SignedFigure value={position.held ? total.unrealized_pnl : 0} size="xl" />
          {position.held && total.unrealized_pnl != null ? <DeltaChip value={total.unrealized_pnl_pct} big /> : null}
        </div>
        <span className="small muted">{position.held ? <>sul carico di <span className="figure">{formatCurrency(total.cost_basis)}</span></> : "posizione chiusa"}</span>
      </div>
      <div className="position-facts">
        <div className="ledger-row"><span>{bond ? "Nominale" : "Quantità"}</span><span className="figure">{formatNumber(total.quantity, bond ? 0 : 4).replace(/,0+$/, "")}{bond ? "" : " quote"}</span></div>
        <div className="ledger-row"><span>Valore</span><span className="figure">{total.market_value == null ? "n.d." : formatCurrency(total.market_value)}</span></div>
        <div className="ledger-row"><span>Prezzo medio di carico</span><span className="figure">{priceIn(card, total.avg_price)}</span></div>
        <div className="ledger-row ledger-sub"><span>Realizzato netto</span><SignedFigure value={realized} /></div>
        {quiet ? <p className="small muted ledger-indent">
          {card.instrument_type === "etf" && /accum/i.test(String(card.distribution_policy ?? "")) ? "Nessuna vendita; ad accumulazione, niente dividendi." : "Nessuna vendita e nessun provento incassato."}
        </p> : <>
          {total.realized_pnl ? <div className="ledger-row ledger-indent"><i className="legend-dot" style={{ background: "var(--seq-5)" }} />Vendite<SignedFigure value={total.realized_pnl} /></div> : null}
          {coupons ? <div className="ledger-row ledger-indent"><i className="legend-dot" style={{ background: "var(--seq-3)" }} />{accrued ? "Cedole incassate" : "Cedole"}<span className="figure">{formatCurrency(coupons)}</span></div> : null}
          {accrued ? <div className="ledger-row ledger-indent" title={ACCRUED_HINT}><i className="legend-dot legend-dot-hollow" style={{ borderColor: "var(--seq-3)" }} />{accruedLabel(accrued)}<span className="figure">{formatCurrency(-accrued)}</span></div> : null}
          {dividends ? <div className="ledger-row ledger-indent"><i className="legend-dot" style={{ background: "var(--seq-1)" }} />Dividendi<span className="figure">{formatCurrency(dividends)}</span></div> : null}
        </>}
        <div className="ledger-row ledger-total"><span>Risultato complessivo</span><SignedFigure value={result} /></div>
        {edge != null ? <p className="small muted ledger-note">Contro un PAC regolare nello stesso periodo: <SignedFigure value={edge} kind="percent" /></p> : null}
      </div>
    </div>
  </Card>;
}

function CharacteristicsCard({ card, onView }: { card: InstrumentCardDetail; onView: (view: View) => void }) {
  const rows: [string, unknown][] = (() => {
    if (card.primary_identifier_type === "name" || card.fixed_yield != null) {
      // Una polizza o un fondo non quotato: niente TER né domicilio, conta come
      // si calcola il valore.
      return [
        ["Compagnia o gestore", card.issuer],
        ["Categoria predefinita", card.default_category ? categoryLabel(card.default_category) : null],
        ["Rendimento fisso", card.fixed_yield == null ? "nessuno: prezzi a mano"
          : `${formatPercent(card.fixed_yield, 2)} annuo, consolidato a ogni anniversario`],
        ["Decorrenza", card.issue_date ? formatDate(card.issue_date) : null],
        ["Scadenza", card.maturity_date ? formatDate(card.maturity_date) : null],
        ["Valuta", card.currency],
      ];
    }
    switch (card.instrument_type) {
      case "etf":
      case "fund":
        return [
          ["Classe di attivo", card.asset_class],
          ["Categoria predefinita", card.default_category ? categoryLabel(card.default_category) : null],
          ["TER", card.expense_ratio == null ? null : `${formatPercent(card.expense_ratio * 100, 2)} annuo`],
          ["Distribuzione", card.distribution_policy],
          ["Domicilio", card.domicile],
          ["Emittente", card.issuer],
        ];
      case "bond":
        return [
          ["Emittente", [card.issuer, bondIssuerTypeLabel(card.issuer_type)].filter(Boolean).join(" · ")],
          ["Cedola", card.coupon_rate == null ? null : `${formatPercent(card.coupon_rate, 2)} annuo, ${couponFrequencyLabel(card.coupon_frequency).toLowerCase()}`],
          ["Scadenza", card.maturity_date ? formatDate(card.maturity_date) : null],
          ["Rimborso", `${formatNumber(card.redemption_price ?? 100, 2)} per 100`],
          ["Taglio minimo", card.min_lot == null ? null : formatNumber(card.min_lot, 0)],
          ["Quotazione", quotationModeLabel(card.quotation_mode)],
        ];
      case "stock":
        return [["Settore", card.sector], ["Paese", card.country], ["Mercato", card.exchange], ["Valuta", card.currency],
          ["Categoria predefinita", card.default_category ? categoryLabel(card.default_category) : null]];
      case "index":
        return [["Rendimento", totalReturnLabel(card.total_return)], ["Valuta", card.currency], ["Ticker", card.yahoo_symbol]];
      default:
        return [["Sottostante", card.underlying], ["Tipologia", card.certificate_type], ["Emittente", card.issuer],
          ["Barriera", card.capital_barrier_pct == null ? null : formatPercent(card.capital_barrier_pct)], ["Valuta", card.currency]];
    }
  })();
  return <Card title="Caratteristiche" aside={<button type="button" className="link-action" onClick={() => onView("details")}>Tutta l'anagrafica</button>}>
    {card.description ? <p className="card-lead">{card.description}</p> : null}
    <dl className="kv-list">
      {rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value == null || value === "" ? "n.d." : String(value)}</dd></div>)}
    </dl>
  </Card>;
}

function CompositionBrief({ card, onView }: { card: InstrumentCardDetail; onView: (view: View) => void }) {
  const snapshotId = card.selected_snapshot?.id;
  const [snapshot, setSnapshot] = useState<HoldingSnapshot | null>(null);
  useEffect(() => {
    if (!snapshotId) return;
    let current = true;
    getHoldingSnapshot(card.id, snapshotId).then((value) => { if (current) setSnapshot(value); }).catch(() => undefined);
    return () => { current = false; };
  }, [card.id, snapshotId]);
  const selected = card.selected_snapshot;
  if (!selected) {
    return <Card title="Composizione in breve"><p className="empty-state">Nessuna composizione salvata.
      <button type="button" className="link-action" onClick={() => onView("composition")}>Vai alla composizione</button></p></Card>;
  }
  const classes = assetAllocationItems(card.exposure?.shares ?? null);
  const exposures = snapshot?.exposures ?? selected.exposures;
  const country = exposures?.countries?.[0];
  const sector = exposures?.sectors?.[0];
  const top = (snapshot?.rows ?? []).filter((row) => row.weight_pct != null).sort((a, b) => (b.weight_pct ?? 0) - (a.weight_pct ?? 0)).slice(0, 5);
  return <Card title="Composizione in breve" aside={<span>{plural(selected.rows_count, "titolo", "titoli")}{selected.as_of ? ` · al ${formatDate(String(selected.as_of).slice(0, 10))}` : ""}</span>}>
    {classes.length ? <>
      <div className="stack-bar stack-bar-thin" role="img" aria-label={classes.map((item) => `${item.label} ${formatWeight(item.weight)}`).join(", ")}>
        {classes.map((item) => <span key={item.label} style={{ width: `${item.weight}%`, background: ASSET_CLASS_COLORS[item.label] ?? "var(--muted)" }} />)}
      </div>
      <div className="legend">
        {classes.map((item) => <span key={item.label}><i className="legend-dot" style={{ background: ASSET_CLASS_COLORS[item.label] ?? "var(--muted)" }} />{item.label.replace("Liquidita'", "Liquidità")}<b className="figure">{formatPercent(item.weight, 1)}</b></span>)}
        {country ? <span>{country.label} <b className="figure">{formatPercent(country.weight_pct, 1)}</b></span> : null}
        {sector ? <span>{sector.label} <b className="figure">{formatPercent(sector.weight_pct, 1)}</b></span> : null}
      </div>
    </> : null}
    {top.length ? <>
      <span className="label brief-label">Prime società</span>
      <table className="data-table data-table-compact"><tbody>
        {top.map((row, index) => <tr key={`${row.isin ?? row.name}-${index}`}>
          <td><strong>{row.name ?? row.symbol}</strong><span className="sub">{[row.sector, row.country].filter(Boolean).join(" · ")}</span></td>
          <td className="num">{formatPercent(row.weight_pct ?? 0, 2)}</td>
        </tr>)}
      </tbody></table>
    </> : snapshotId ? <p className="small muted">Carico i titoli…</p> : null}
    <button type="button" className="link-action" onClick={() => onView("composition")}>Tutta la composizione</button>
  </Card>;
}

function CouponsCard({ market, position }: { market: CardMarket; position: CardPosition | null }) {
  const info = market.bond!;
  const nominal = position?.held ? position.total.quantity : 0;
  const base = nominal || 100;
  const gross = info.coupon_per_100 * base / 100;
  const net = info.tax_rate == null ? null : gross * (1 - info.tax_rate / 100);
  const shown = info.coupons.slice(0, 4);
  const last = info.coupons[info.coupons.length - 1];
  const redemption = info.redemption * base / 100;
  const totalGross = gross * info.coupons.length + redemption;
  const totalNet = net == null ? null : net * info.coupons.length + redemption;
  return <Card title="Cedole e rimborso" aside={<span>{nominal ? `sul tuo nominale di ${formatNumber(nominal, 0)}` : "per 100 di nominale"}</span>}>
    {info.coupons.length ? <table className="data-table data-table-compact">
      <thead><tr><th>Data</th><th className="num">Lorda</th><th className="num">Netta</th></tr></thead>
      <tbody>
        {shown.map((day) => <tr key={day}><td>{formatDate(day)}</td><td className="num">{formatCurrency(gross)}</td><td className="num">{net == null ? "n.d." : formatCurrency(net)}</td></tr>)}
        {info.coupons.length > shown.length + 1 ? <tr><td colSpan={3} className="muted small">… altre {info.coupons.length - shown.length - 1} cedole</td></tr> : null}
        {last && !shown.includes(last) ? <tr><td>{formatDate(last)} <span className="muted">con il rimborso</span></td><td className="num">{formatCurrency(gross + redemption)}</td><td className="num">{net == null ? "n.d." : formatCurrency(net + redemption)}</td></tr> : null}
      </tbody>
      <tfoot><tr><td>Da incassare</td><td className="num">{formatCurrency(totalGross)}</td><td className="num">{totalNet == null ? "n.d." : formatCurrency(totalNet)}</td></tr></tfoot>
    </table> : <p className="empty-state">Nessuna cedola futura: cedola, frequenza o scadenza mancano nella scheda.</p>}
  </Card>;
}

const USE_LABELS: Record<string, string> = {
  real: "Portafoglio", model: "Modello", target: "Obiettivo", benchmark: "Benchmark", watchlist: "Analisi salvata",
  equivalent: "Equivalenti", tax_scenario: "Scenario fiscale", project: "Progetto CMA", state: "Piano",
};

function UsesCard({ usage, position }: { usage: CardUsageData | null; position: CardPosition | null }) {
  const uses = (usage?.uses ?? []).filter((use) => USE_LABELS[use.kind]);
  const quantities = new Map((position?.portfolios ?? []).map((item) => [item.portfolio_id, item]));
  return <Card title="Dove lo usi" aside={<span>solo i tuoi utilizzi</span>}>
    {uses.length ? <table className="data-table use-table"><tbody>
      {uses.map((use, index) => {
        const held = quantities.get(use.id);
        const detail = use.kind === "real"
          ? [held?.open ? `${formatNumber(held.quantity, 4).replace(/,0+$/, "")} quote` : use.closed ? "posizione chiusa" : null,
            use.transaction_count != null ? plural(use.transaction_count, "operazione", "operazioni") : null].filter(Boolean).join(" · ")
          : use.kind === "model" && use.positions?.[0]?.weight_pct != null ? `${formatPercent(use.positions[0].weight_pct, 0)} del modello`
            : use.kind === "benchmark" ? "nel grafico, nel confronto e nella regressione" : "";
        return <tr key={`${use.kind}-${use.id}-${index}`}>
          <td className="muted">{USE_LABELS[use.kind]}{use.kind === "benchmark" ? " di" : ""}</td>
          <td>{use.href ? <Link to={use.href}>{use.name}</Link> : use.name}{detail ? <span className="sub">{detail}</span> : null}</td>
        </tr>;
      })}
    </tbody></table> : <p className="empty-state">Non lo usi in portafogli, modelli o analisi.</p>}
    {usage?.used_elsewhere ? <p className="small muted">Lo usano anche altri utenti: i loro collegamenti restano privati.</p> : null}
  </Card>;
}

/** La nota personale si salva da sola, poco dopo l'ultima modifica. */
function NoteCard({ cardId, note, onSaved }: { cardId: string; note: string; onSaved: (note: string) => void }) {
  const [text, setText] = useState(note);
  const [state, setState] = useState<{ kind: "idle" | "saving" | "saved" | "error"; at?: Date; error?: string }>({ kind: "idle" });
  const saved = useRef(note);
  useEffect(() => { setText(note); saved.current = note; }, [cardId, note]);
  useEffect(() => {
    if (text === saved.current) return;
    const timer = window.setTimeout(() => {
      setState({ kind: "saving" });
      savePrivateCardNote(cardId, text).then((result) => {
        saved.current = result.note;
        onSaved(result.note);
        setState({ kind: "saved", at: new Date() });
      }).catch((error) => setState({ kind: "error", error: errorMessage(error) }));
    }, 800);
    return () => window.clearTimeout(timer);
  }, [text, cardId]);
  const status = state.kind === "saving" ? "salvataggio…"
    : state.kind === "saved" && state.at ? `salvata alle ${state.at.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}`
      : state.kind === "error" ? "non salvata" : "";
  return <Card title="La tua nota" aside={<span>visibile solo a te{status ? ` · ${status}` : ""}</span>}>
    <textarea className="note-area" aria-label="La tua nota sullo strumento" maxLength={10000} value={text}
      placeholder="Perché lo hai scelto, quando comprare o vendere…" onChange={(event) => setText(event.target.value)} />
    {state.kind === "error" ? <p className="field-error" role="alert">{state.error}</p> : null}
    <p className="small muted">Si salva da sola mentre scrivi. Le note condivise con tutti stanno in Anagrafica.</p>
  </Card>;
}
