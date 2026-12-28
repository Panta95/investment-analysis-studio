import { Fragment, useState, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";

import TaxLossExplanation from "../../components/TaxLossExplanation";
import { SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { downloadText, toCsv } from "../../lib/downloads";
import { formatCurrency, formatDate, formatPercent, formatSignedCurrency, plural } from "../../lib/format";
import type { FiscalEvent, TaxWorkspace } from "../../types/tax";
import type { PortfolioSummary } from "../../types/portfolio";
import {
  EVENT_COLORS, balanceAfter, cents, differs, eventLabel, lossMove, registerRows, settlementStateLabel, type RegisterRow, type TaxTab
} from "./model";

type Kind = "" | "result" | "capital" | "expiry" | "tax";
const KINDS: { value: Kind; label: string }[] = [
  { value: "", label: "Tutti" },
  { value: "result", label: "Plus e minus" },
  { value: "capital", label: "Redditi di capitale" },
  { value: "expiry", label: "Scadenze" },
  { value: "tax", label: "Con imposta" },
];

const DATE_SOURCES: Record<string, string> = {
  manual: "data dell'operazione inserita a mano",
  simulazione: "simulazione",
};

/**
 * Il registro fiscale: una riga per evento e per scadenza, così il saldo delle
 * minus si segue di riga in riga. Il calcolo si apre sotto la riga. Ricerca e
 * filtri su una riga; l'ordine si cambia dall'intestazione della data.
 */
export default function RegisterTab({ workspace, portfolios, onTab, onAdjust }: {
  workspace: TaxWorkspace;
  portfolios: PortfolioSummary[];
  onTab: (tab: TaxTab, hash?: string) => void;
  onAdjust: (transactionId: string) => void;
}) {
  const ledger = workspace.ledger;
  const all = registerRows(ledger);
  const [query, setQuery] = useState("");
  const [period, setPeriod] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [portfolio, setPortfolio] = useState("");
  const [kind, setKind] = useState<Kind>("");
  const [descending, setDescending] = useState(true);
  const [open, setOpen] = useState<string | null>(null);

  const names = new Map(portfolios.map((item) => [item.id, item.name]));
  const years = [...new Set(all.map((row) => row.date.slice(0, 4)))].sort().reverse();
  const memberIds = [...new Set(ledger.state.events.map((event) => event.portfolio_id))];
  const needle = query.trim().toLowerCase();
  const settlementsById = new Map(ledger.settlements.map((item) => [item.id, item]));
  const range = period === "custom" ? [from, to] : period ? [`${period}-01-01`, `${period}-12-31`] : ["", ""];
  const filtered = all.filter((row) => {
    if (range[0] && row.date < range[0]) return false;
    if (range[1] && row.date > range[1]) return false;
    if (row.kind === "expiry") {
      return !needle && !portfolio && (kind === "" || kind === "expiry");
    }
    const event = row.event;
    if (needle && !`${event.card_name} ${event.isin ?? ""}`.toLowerCase().includes(needle)) return false;
    if (portfolio && event.portfolio_id !== portfolio) return false;
    if (kind === "expiry") return false;
    if (kind === "result" && Math.abs(event.fiscal_result - event.capital_income) < 0.005) return false;
    if (kind === "capital" && event.capital_income <= 0) return false;
    if (kind === "tax" && event.operative_tax <= 0) return false;
    return true;
  });
  const rows = descending ? [...filtered].reverse() : filtered;
  const totalMove = cents(filtered.reduce((sum, row) => sum + lossMove(row), 0));
  const totalTax = cents(filtered.reduce((sum, row) => sum + (row.kind === "event" ? row.event.operative_tax : 0), 0));
  const totalResult = cents(filtered.reduce((sum, row) => sum + (row.kind === "event" ? row.event.fiscal_result : 0), 0));
  const lastBalance = filtered.length ? balanceAfter(filtered[filtered.length - 1]) : null;
  const expiries = filtered.filter((row) => row.kind === "expiry").length;
  const filtering = Boolean(needle || period || portfolio || kind);

  function exportCsv() {
    const lines: (string | number)[][] = [["Data fiscale", "Evento", "Strumento", "ISIN", "Portafoglio", "Risultato fiscale", "Reddito di capitale", "Minus nuove", "Minus usate", "Minus scadute", "Saldo prima", "Saldo dopo", "Aliquota", "Imposta calcolata", "Imposta"]];
    for (const row of filtered) {
      if (row.kind === "expiry") {
        lines.push([row.date, "Scadenza", `Minus di origine ${row.bucket.year}`, "", "", "", "", "", "", Number(row.bucket.amount), cents(row.bucket.balance_after + Number(row.bucket.amount)), row.bucket.balance_after, "", "", ""]);
      } else {
        const e = row.event;
        lines.push([row.date, eventLabel(e), e.card_name, e.isin ?? "", names.get(e.portfolio_id) ?? "", e.fiscal_result, e.capital_income, e.generated, e.used, "", e.balance_before, e.balance_after, e.rate, e.tax, e.operative_tax]);
      }
    }
    lines.push(["Totale", "", "", "", "", totalResult, "", "", "", "", "", lastBalance ?? "", "", "", totalTax]);
    downloadText(toCsv(lines, { separator: ";", bom: true }), "registro-fiscale.csv", "text/csv;charset=utf-8");
  }

  function toggle(id: string) { setOpen((current) => current === id ? null : id); }
  const keyToggle = (id: string) => (event: KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(id); }
  };

  return <Card title="Registro fiscale" className="tax-register" aside={<span>Clic su una riga per il calcolo</span>}>
    <form className="tax-filters" aria-label="Filtri del registro" onSubmit={(event) => event.preventDefault()}>
      <label className="field-stack compact-field tax-search"><span>Cerca</span>
        <input type="search" placeholder="Strumento o ISIN" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      <label className="field-stack compact-field"><span>Periodo</span>
        <select value={period} onChange={(event) => setPeriod(event.target.value)}>
          <option value="">{ledger.state.snapshot_date ? `Dalla lettura del ${formatDate(ledger.state.snapshot_date)}` : "Tutto"}</option>
          {years.map((year) => <option key={year} value={year}>{year}</option>)}
          <option value="custom">Scegli le date…</option>
        </select></label>
      {period === "custom" ? <>
        <label className="field-stack compact-field"><span>Dal</span><input type="date" value={from} onChange={(event) => setFrom(event.target.value)} /></label>
        <label className="field-stack compact-field"><span>Al</span><input type="date" value={to} onChange={(event) => setTo(event.target.value)} /></label>
      </> : null}
      {memberIds.length > 1 ? <label className="field-stack compact-field"><span>Portafoglio</span>
        <select value={portfolio} onChange={(event) => setPortfolio(event.target.value)}>
          <option value="">Tutti i portafogli</option>
          {memberIds.map((id) => <option key={id} value={id}>{names.get(id) ?? "Portafoglio"}</option>)}
        </select></label> : null}
      <label className="field-stack compact-field"><span>Eventi</span>
        <select value={kind} onChange={(event) => setKind(event.target.value as Kind)}>
          {KINDS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select></label>
      {filtering ? <button type="button" className="button button-quiet" onClick={() => { setQuery(""); setPeriod(""); setPortfolio(""); setKind(""); }}>Azzera filtri</button> : null}
      <button type="button" className="button" disabled={!filtered.length} onClick={exportCsv}><Icon name="download" />Esporta CSV</button>
    </form>

    <div className="table-wrap"><table className="data-table tax-register-table">
      <thead><tr>
        <th aria-sort={descending ? "descending" : "ascending"}>
          <button type="button" className="tax-sort" onClick={() => setDescending((value) => !value)}
            aria-label={`Data fiscale, ${descending ? "dalla più recente" : "dalla meno recente"}: cambia ordine`}>
            Data fiscale <Icon name={descending ? "down" : "up"} size={12} />
          </button>
        </th>
        <th>Evento</th>
        <th>Strumento</th>
        <th className="num">Risultato fiscale<span className="sub">plus/minus o reddito di capitale</span></th>
        <th className="num">Minus<span className="sub">nuove o usate</span></th>
        <th className="num">Saldo minus</th>
        <th className="num">Imposta</th>
        <th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {rows.map((row) => {
          const isOpen = open === row.id;
          return <Fragment key={row.id}>
            <tr id={`register-${row.id}`} className={`clickable-row${isOpen ? " is-open" : ""}${row.kind === "expiry" ? " tax-expiry-row" : ""}`}
              tabIndex={0} aria-expanded={isOpen} onClick={() => toggle(row.id)} onKeyDown={keyToggle(row.id)}>
              {row.kind === "expiry" ? <ExpiryCells row={row} /> : <EventCells event={row.event} portfolioName={names.get(row.event.portfolio_id)} settlement={row.event.settlements.map((id) => settlementsById.get(id)).find(Boolean)} />}
              <td className="chev-cell"><Icon name={isOpen ? "down" : "right"} size={14} /></td>
            </tr>
            {isOpen ? <tr className="detail-row"><td colSpan={8}>
              {row.kind === "expiry" ? <ExpiryDetail row={row} /> : <EventDetail event={row.event} workspace={workspace} onTab={onTab} onAdjust={onAdjust} />}
            </td></tr> : null}
          </Fragment>;
        })}
        {!rows.length ? <tr><td colSpan={8} className="empty-state">{filtering
          ? "Nessun evento per i filtri scelti."
          : "Nessun evento fiscale: gli acquisti formano il costo fiscale; vendite, rimborsi e proventi alimentano il registro."}</td></tr> : null}
      </tbody>
      {rows.length ? <tfoot><tr>
        <td colSpan={3}>{plural(filtered.length, "riga", "righe")}{expiries ? ` · ${plural(filtered.length - expiries, "evento", "eventi")} e ${plural(expiries, "scadenza", "scadenze")}` : ""}</td>
        <td className="num"><SignedFigure value={totalResult} /></td>
        <td className="num figure">{formatSignedCurrency(totalMove)}</td>
        <td className="num figure">{formatCurrency(lastBalance)}</td>
        <td className="num figure">{formatCurrency(totalTax)}</td>
        <td />
      </tr></tfoot> : null}
    </table></div>
  </Card>;
}

function EventCells({ event, portfolioName, settlement }: { event: FiscalEvent; portfolioName?: string; settlement?: ReturnType<typeof findSettlement> }) {
  const income = event.type === "dividend";
  const diverse = cents(event.fiscal_result - event.capital_income);
  const onlyCapital = Math.abs(diverse) < 0.005 && event.capital_income > 0;
  const fees = event.loss_components && event.loss_components.result === 0 && event.loss_components.fees > 0;
  return <>
    <td className="figure">{formatDate(event.fiscal_date)}</td>
    <td><span className="tax-op"><i style={{ background: income ? EVENT_COLORS.income : EVENT_COLORS.sale }} />{eventLabel(event)}</span></td>
    <td><span className="row-name">{event.card_name}</span><span className="sub">{[event.isin, portfolioName].filter(Boolean).join(" · ")}</span></td>
    <td className="num">
      <SignedFigure value={event.fiscal_result} />
      {onlyCapital ? <span className="sub">reddito di capitale</span>
        : event.capital_income > 0 ? <span className="sub">di cui {formatCurrency(event.capital_income)} reddito di capitale</span>
          : event.rate < 26 && Math.abs(event.equivalent_26) >= 0.005 ? <span className="sub">{formatSignedCurrency(event.equivalent_26)} al 26 %</span> : null}
    </td>
    <td className="num">
      {event.generated > 0 ? <><span className="figure">{formatSignedCurrency(event.generated)}</span><span className="sub">{fees ? "da commissioni" : "nuove"}</span></> : null}
      {event.used > 0 ? <><span className="figure">{formatSignedCurrency(-event.used)}</span><span className="sub">usate</span></> : null}
      {!event.generated && !event.used ? <span className="muted">—</span> : null}
    </td>
    <td className="num figure tax-balance-cell">{formatCurrency(event.balance_after)}</td>
    <td className="num">
      {event.operative_tax > 0 ? <><span className="figure">{formatCurrency(event.operative_tax)}</span>
        <span className="sub">{differs(event.operative_tax, event.tax) ? `calcolata ${formatCurrency(event.tax)}` : settlement ? settlementStateLabel(settlement).toLowerCase() : ""}</span></>
        : differs(event.tax, 0) ? <><span className="muted">—</span><span className="sub">calcolata {formatCurrency(event.tax)}</span></> : <span className="muted">—</span>}
    </td>
  </>;
}

const findSettlement = (workspace: TaxWorkspace, id: string) => workspace.ledger.settlements.find((item) => item.id === id);

function ExpiryCells({ row }: { row: Extract<RegisterRow, { kind: "expiry" }> }) {
  return <>
    <td className="figure">{formatDate(row.date)}</td>
    <td><span className="tax-op"><i style={{ background: EVENT_COLORS.expiry }} />Scadenza</span></td>
    <td><span className="row-name">Minus di origine {row.bucket.year}</span><span className="sub">quattro anni dopo l'anno di origine</span></td>
    <td className="num muted">—</td>
    <td className="num"><span className="figure">{formatSignedCurrency(-Number(row.bucket.amount))}</span><span className="sub">scadute</span></td>
    <td className="num figure tax-balance-cell">{formatCurrency(row.bucket.balance_after)}</td>
    <td className="num muted">—</td>
  </>;
}

function ExpiryDetail({ row }: { row: Extract<RegisterRow, { kind: "expiry" }> }) {
  return <div className="tax-detail">
    <section className="card">
      <h3>Scadenza</h3>
      <dl className="tax-kv">
        <div><dt>Minus di origine {row.bucket.year} non usate</dt><dd className="figure">{formatCurrency(Number(row.bucket.amount))}</dd></div>
        <div><dt>Saldo prima</dt><dd className="figure">{formatCurrency(cents(row.bucket.balance_after + Number(row.bucket.amount)))}</dd></div>
        <div><dt>Saldo dopo</dt><dd className="figure">{formatCurrency(row.bucket.balance_after)}</dd></div>
      </dl>
      <p className="small muted">Le minus si possono usare fino al 31 dicembre del quarto anno dopo quello in cui sono nate; poi escono dal saldo. Si usano sempre prima le più vecchie.</p>
    </section>
  </div>;
}

function EventDetail({ event, workspace, onTab, onAdjust }: { event: FiscalEvent; workspace: TaxWorkspace; onTab: (tab: TaxTab, hash?: string) => void; onAdjust: (id: string) => void }) {
  const settlements = event.settlements.map((id) => findSettlement(workspace, id)).filter((item) => item != null);
  const diverse = cents(event.fiscal_result - event.capital_income);
  const adjusted = Boolean(workspace.wallet.adjustments[event.id]);
  return <div className="tax-detail">
    <section className="card">
      <h3>Calcolo</h3>
      <dl className="tax-kv">
        {Math.abs(diverse) >= 0.005 ? <div><dt>Plus o minus (redditi diversi)</dt><dd><SignedFigure value={diverse} /></dd></div> : null}
        {event.rate < 26 && Math.abs(event.equivalent_26) >= 0.005 ? <div className="tax-kv-indent"><dt>equivalente al 26 %</dt><dd className="figure">{formatSignedCurrency(event.equivalent_26)}</dd></div> : null}
        {event.capital_income > 0 ? <div><dt>Reddito di capitale</dt><dd className="figure">{formatCurrency(event.capital_income)}</dd></div> : null}
        {event.allocations.map((allocation) => <div key={allocation.year ?? "none"} className="tax-kv-indent">
          <dt>minus usate di origine {allocation.year ?? "non indicata"}</dt><dd className="figure">{formatSignedCurrency(-allocation.amount)}</dd>
        </div>)}
        {event.generated > 0 ? <div><dt>Nuove minus</dt><dd className="figure">{formatSignedCurrency(event.generated)}</dd></div> : null}
        <div><dt>Imponibile dopo le minus, al 26 %</dt><dd className="figure">{formatCurrency(event.taxable_26)}</dd></div>
        <div className="tax-kv-strong"><dt>Imposta calcolata</dt><dd className="figure">{formatCurrency(event.tax)}</dd></div>
        <div><dt>Risultato economico</dt><dd><SignedFigure value={event.economic_result} /></dd></div>
      </dl>
      <TaxLossExplanation event={event} />
    </section>
    <section className="card">
      <h3>Date e profilo</h3>
      <dl className="tax-kv">
        <div><dt>Data fiscale</dt><dd className="figure">{formatDate(event.fiscal_date)}</dd></div>
        <div><dt>Fonte della data</dt><dd>{DATE_SOURCES[event.date_source] ?? event.date_source}</dd></div>
        <div><dt>Aliquota</dt><dd className="figure">{formatPercent(event.rate, 2)}</dd></div>
        <div><dt>Periodo del profilo</dt><dd>{profilePeriod(event)}</dd></div>
        <div><dt>Saldo prima</dt><dd className="figure">{formatCurrency(event.balance_before)}</dd></div>
      </dl>
      {event.profile?.provisional ? <p className="small warn-text">Periodo da aggiornare: usata provvisoriamente l'aliquota precedente.</p> : null}
      {event.warnings.length ? <ul className="tax-warnings">{[...new Set(event.warnings)].map((warning) => <li key={warning}>{warning}</li>)}</ul> : null}
    </section>
    <section className="card">
      <h3>Imposta</h3>
      <dl className="tax-kv">
        {settlements.length ? settlements.map((settlement) => <div key={settlement!.id}>
          <dt>{settlementStateLabel(settlement!)} · {formatDate(settlement!.payment_date)}</dt>
          <dd className="figure">{formatCurrency(settlement!.allocations[event.id] ?? settlement!.parts[event.id] ?? 0)}</dd>
        </div>) : <div><dt>Nessuna imposta</dt><dd className="figure">{formatCurrency(0)}</dd></div>}
        {event.recorded_tax > 0 ? <div><dt>Trattenuta nell'operazione</dt><dd className="figure">{formatCurrency(event.recorded_tax)}</dd></div> : null}
      </dl>
      <div className="tax-links">
        <Link className="link-action" to={`/portfolios/real/${event.portfolio_id}?tab=transactions&transaction=${event.id}`}>Apri l'operazione</Link>
        <Link className="link-action" to={`/instruments/${event.card_id}?view=tax`}>Scheda fiscale dello strumento</Link>
        {settlements.filter((item) => !item!.inline).map((settlement) => <button key={settlement!.id} type="button" className="link-action"
          onClick={() => onTab("taxes", `#settlement-${settlement!.id}`)}>Vedi l'addebito del {formatDate(settlement!.payment_date)}</button>)}
        <button type="button" className="link-action" onClick={() => onAdjust(event.id)}>{adjusted ? "Modifica la rettifica" : "Rettifica il calcolo"}</button>
      </div>
    </section>
  </div>;
}

/** Il periodo dell'aliquota usata: "sempre" per un profilo senza decorrenze. */
function profilePeriod(event: FiscalEvent) {
  const start = event.profile?.period_start, end = event.profile?.period_end;
  if (!start) return "profilo suggerito";
  const open = start <= "1901-01-01";
  if (open && !end) return "sempre";
  return `${open ? "" : `dal ${formatDate(start)}`}${end ? `${open ? "fino" : ""} al ${formatDate(end)}` : ""}`.trim();
}
