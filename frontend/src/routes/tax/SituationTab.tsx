import { useState } from "react";

import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { formatCurrency, formatDate, formatSignedCurrency, plural } from "../../lib/format";
import type { LossBucket, TaxWorkspace } from "../../types/tax";
import LossPathChart from "./LossPathChart";
import {
  GOVERNMENT_WEIGHT, STANDARD_RATE, cents, daysBetween, expiryYear, lastReading, monthsBetween, readingTotal,
  settlementKind, settlementStateLabel, settlementTone, timeLeft, yearOf, type TaxTab
} from "./model";

/**
 * La situazione dello zainetto in una pagina: le minus con le loro scadenze, le
 * imposte dell'anno come in un estratto conto, il percorso delle minus dalla
 * lettura della banca a oggi, i prossimi addebiti e il controllo con la banca.
 * È l'unica scheda con la sintesi: le altre hanno la fascia.
 */
export default function SituationTab({ workspace, onTab, onReading }: {
  workspace: TaxWorkspace;
  onTab: (tab: TaxTab, hash?: string) => void;
  onReading: () => void;
}) {
  return <div className="tax-grid">
    <div className="tax-summary">
      <LossesCard workspace={workspace} onSimulate={() => onTab("simulator")} />
      <TaxesCard workspace={workspace} />
    </div>
    <PathCard workspace={workspace} />
    <div className="tax-summary tax-summary-even">
      <NextChargesCard workspace={workspace} onTab={onTab} />
      <BankCheckCard workspace={workspace} onReading={onReading} onTab={onTab} />
    </div>
  </div>;
}

const SHADES = ["var(--seq-5)", "var(--seq-4)", "var(--seq-3)", "var(--seq-2)", "var(--seq-1)"];

function LossesCard({ workspace, onSimulate }: { workspace: TaxWorkspace; onSimulate: () => void }) {
  const state = workspace.state;
  const asOf = state.as_of;
  const year = Number(asOf.slice(0, 4));
  const buckets = state.buckets.filter((bucket) => Number(bucket.amount) > 0);
  const total = buckets.reduce((sum, bucket) => sum + Number(bucket.amount), 0);
  const expiring = state.expiring_this_year;
  const endOfYear = `${year}-12-31`;
  const color = (bucket: LossBucket, index: number) => bucket.year != null && expiryYear(bucket.year) === year ? "var(--estimate)" : SHADES[Math.min(index, SHADES.length - 1)];
  return <section className="card tax-losses">
    <span className="label">Minus disponibili al {formatDate(asOf)}</span>
    <strong className="figure figure-hero">{formatCurrency(state.balance)}</strong>
    <p className="small muted">Equivalenti al 26 %: sono basi imponibili da compensare con plus future, non crediti d'imposta.</p>
    <dl className="tax-mini-stats">
      <div><dt className="label">Risparmio fiscale potenziale</dt><dd className="figure">{formatCurrency(state.potential_tax_saving)}</dd><dd className="small muted">26 % delle minus</dd></div>
      <div><dt className="label">In scadenza quest'anno</dt><dd className={`figure${expiring > 0 ? " warn-text" : ""}`}>{formatCurrency(expiring)}</dd>
        <dd className="small muted">{expiring > 0 ? timeLeft(asOf, endOfYear) : "niente scade il 31/12"}</dd></div>
    </dl>
    {buckets.length ? <div className="tax-expiry">
      <span className="label">Quando scadono</span>
      <div className="tax-split-bar" role="img" aria-label={`Minus per anno di scadenza: ${buckets.map((bucket) => `${bucket.year == null ? "anno non indicato" : `31/12/${expiryYear(bucket.year)}`} ${formatCurrency(Number(bucket.amount))}`).join(", ")}`}>
        {buckets.map((bucket, index) => <span key={bucket.year ?? "none"} style={{ width: `${(Number(bucket.amount) / total) * 100}%`, background: color(bucket, index) }} />)}
      </div>
      <ul className="tax-expiry-list">
        {buckets.map((bucket, index) => {
          const soon = bucket.year != null && expiryYear(bucket.year) === year;
          return <li key={bucket.year ?? "none"} className={soon ? "is-soon" : undefined}>
            <i className="legend-dot" style={{ background: color(bucket, index) }} />
            <span>{bucket.year == null ? "Anno di origine non indicato: non scade" : <>Scadono il 31/12/{expiryYear(bucket.year)} <span className="muted">· origine {bucket.year}</span></>}</span>
            <span className="tax-when">{bucket.year == null ? "" : timeLeft(asOf, `${expiryYear(bucket.year)}-12-31`)}</span>
            <span className="figure">{formatCurrency(Number(bucket.amount))}</span>
          </li>;
        })}
      </ul>
    </div> : <p className="empty-state">Nessuna minus disponibile: le vendite in perdita le creeranno, e si useranno con le plus successive.</p>}
    {expiring > 0 ? <div className="tax-hint">
      <p><b>{formatCurrency(expiring)} di minus scadono il {formatDate(endOfYear)}.</b> Per usarle basta una plus di almeno {formatCurrency(expiring)} su azioni, ETC o certificati, oppure di {formatCurrency(cents(expiring / GOVERNMENT_WEIGHT))} su titoli di Stato, entro fine anno. Le minus più vecchie si usano per prime.</p>
      <button type="button" className="button button-small" onClick={onSimulate}>Prova nel simulatore</button>
    </div> : null}
  </section>;
}

function TaxesCard({ workspace }: { workspace: TaxWorkspace }) {
  const ledger = workspace.ledger;
  const current = Number(workspace.state.as_of.slice(0, 4));
  const years = [...new Set([current, ...(ledger.years ?? []).map((item) => item.year)])].sort((a, b) => b - a).slice(0, 4);
  const [chosen, setChosen] = useState(current);
  const year = yearOf(ledger, chosen);
  const rows: [string, string, number][] = [
    ["Ritenute nelle operazioni", "dividendi, cedole e vendite già tassate", year.withheld],
    ["Addebiti separati sul conto", "redditi di capitale degli ETF e dei fondi", year.capital],
    ["Capital gain", "plus di azioni e obbligazioni non compensate", year.capital_gain],
  ];
  const status = year.pending > 0 ? `${formatCurrency(year.pending)} ancora da addebitare` : year.count ? "tutte contabilizzate" : "nessuna imposta";
  return <section className="card tax-taxes">
    <div className="card-head">
      <span className="label">Imposte</span>
      {years.length > 1 ? <div className="segmented segmented-small" role="group" aria-label="Anno delle imposte">
        {years.map((item) => <button key={item} type="button" className={item === chosen ? "active" : undefined} aria-pressed={item === chosen} onClick={() => setChosen(item)}>{item}</button>)}
      </div> : null}
    </div>
    <div className="tax-total-block">
      <span className="small muted">{chosen === current ? `Pagate o da pagare nel ${chosen}` : `Pagate nel ${chosen}`}</span>
      <strong className="figure figure-xl">{formatCurrency(year.total)}</strong>
      <span className="small muted">{year.count ? `${plural(year.count, "imposta", "imposte")} · ${status}` : "nessuna imposta"}</span>
    </div>
    <div className="tax-rows">
      {rows.map(([label, what, amount]) => <div key={label} className="tax-row"><span>{label} <span className="tax-what">· {what}</span></span><span className="figure">{formatCurrency(amount)}</span></div>)}
      <div className="tax-row tax-row-total"><span>Totale {chosen}</span><span className="figure">{formatCurrency(year.total)}</span></div>
    </div>
    {year.suspended > 0 ? <p className="small warn-text">{formatCurrency(year.suspended)} di imposte sospese non sono nel totale: vedi Imposte e addebiti.</p> : null}
    <div className="tax-saved-block">
      <span>Imposte evitate con le minus</span>
      <strong className="figure">{formatCurrency(year.avoided)}</strong>
      <span className="small muted">{year.used > 0 ? `${formatCurrency(year.used)} di minus usate da ${plural(year.offsetting_gains, "plus", "plus")}` : "nessuna minus usata nell'anno"}</span>
    </div>
    <p className="small muted">{year.capital_gain === 0 && year.used > 0
      ? "Le plus dell'anno sono state compensate dalle minus: nessuna imposta sul capital gain. Dividendi e redditi degli ETF non si compensano."
      : `Le imposte evitate sono le minus usate per il ${Math.round(STANDARD_RATE * 100)} %. Dividendi e redditi di capitale degli ETF non si compensano con le minus.`}</p>
  </section>;
}

function PathCard({ workspace }: { workspace: TaxWorkspace }) {
  const ledger = workspace.ledger;
  const state = ledger.state;
  const start = state.snapshot_date;
  const sales = state.events.filter((event) => event.generated > 0);
  const gains = state.events.filter((event) => event.used > 0);
  const feeOnly = sales.filter((event) => event.loss_components && event.loss_components.result === 0 && event.loss_components.fees > 0).length;
  const expired = state.expired;
  const cells: { op?: string; label: string; value: number; detail: string; end?: boolean }[] = [
    { label: start ? "Lettura della banca" : "Saldo iniziale", value: state.initial_balance, detail: start ? formatDate(start) : workspace.wallet.confirmed_zero ? "storico senza minus pregresse" : "da impostare" },
    { op: "+", label: "Nuove minus", value: ledger.summary.generated, detail: sales.length ? `${plural(sales.length - feeOnly, "vendita in perdita", "vendite in perdita")}${feeOnly ? `, ${feeOnly} da commissioni` : ""}` : "nessuna" },
    { op: "−", label: "Usate da plus", value: ledger.summary.used, detail: gains.length ? plural(gains.length, "vendita in guadagno", "vendite in guadagno") : "nessuna" },
    { op: "−", label: "Scadute", value: ledger.summary.expired, detail: expired.length ? expired.map((bucket) => `origine ${bucket.year}, il ${formatDate(bucket.expires_on)}`).join("; ") : "nessuna" },
    { op: "=", label: "Disponibili oggi", value: state.balance, detail: "ricostruite dall'app", end: true },
  ];
  return <Card title="Il percorso delle minus" className="tax-path" aside={<span>{start ? `dalla lettura del ${formatDate(start)} al ${formatDate(state.as_of)}` : `dall'inizio dello storico al ${formatDate(state.as_of)}`}</span>}>
    <dl className="tax-bridge">
      {cells.map((cell) => <div key={cell.label} data-op={cell.op} className={cell.end ? "tax-bridge-end" : undefined}>
        <dt className="label">{cell.label}</dt>
        <dd className="figure">{formatCurrency(cell.value)}</dd>
        <dd className="small muted">{cell.detail}</dd>
      </div>)}
    </dl>
    <LossPathChart ledger={ledger} />
    <p className="small muted">Dividendi e redditi di capitale degli ETF non toccano le minus: compaiono nel registro e nelle imposte, non qui. Passa sul grafico per leggere ogni evento.</p>
  </Card>;
}

function NextChargesCard({ workspace, onTab }: { workspace: TaxWorkspace; onTab: (tab: TaxTab, hash?: string) => void }) {
  const ledger = workspace.ledger;
  const upcoming = ledger.settlements.filter((item) => !item.inline && item.status !== "booked").slice(0, 5);
  const names = new Map(ledger.state.events.map((event) => [event.id, event]));
  return <Card title="Prossimi addebiti" aside={<button type="button" className="link-action" onClick={() => onTab("taxes")}>Tutti gli addebiti</button>}>
    {upcoming.length ? <table className="data-table data-table-compact">
      <tbody>{upcoming.map((settlement) => {
        const parts = Object.keys(settlement.parts).map((id) => names.get(id)).filter((item) => item != null);
        return <tr key={settlement.id}>
          <td className="figure">{formatDate(settlement.payment_date)}<span className="sub">{timeLeft(workspace.state.as_of, settlement.payment_date)}</span></td>
          <td><b>{settlementKind(settlement)}</b><span className="sub">{parts.length === 1 ? `${parts[0]!.card_name}` : plural(parts.length, "operazione", "operazioni")}</span></td>
          <td className="num">{formatCurrency(settlement.amount)}</td>
          <td><Pill tone={settlementTone(settlement)}>{settlementStateLabel(settlement)}</Pill></td>
        </tr>;
      })}</tbody>
    </table> : <p className="empty-state">Nessun addebito in attesa.</p>}
    <p className="small muted">{ledger.automatic
      ? "Gli addebiti automatici scrivono le imposte sul conto alla data prevista, anche dopo un riavvio dell'app."
      : "Gli addebiti automatici non sono attivi: le imposte sono calcolate, ma non scritte sul conto."}</p>
  </Card>;
}

function BankCheckCard({ workspace, onReading, onTab }: { workspace: TaxWorkspace; onReading: () => void; onTab: (tab: TaxTab) => void }) {
  const reading = lastReading(workspace);
  const asOf = workspace.state.as_of;
  const after = reading ? workspace.ledger.state.events.filter((event) => event.fiscal_date > reading.as_of).length : workspace.ledger.state.events.length;
  const months = reading ? monthsBetween(reading.as_of, asOf) : 0;
  const comparison = reading ? workspace.ledger.comparisons.find((item) => item.date === reading.as_of) : undefined;
  return <Card title="Controllo con la banca" aside={<button type="button" className="button button-small" onClick={onReading}>Inserisci una lettura</button>}>
    <dl className="tax-kv">
      <div><dt>Ultima lettura della banca</dt><dd className="figure">{reading ? <>{formatCurrency(readingTotal(reading.buckets))} · {formatDate(reading.as_of)}</> : "nessuna"}</dd></div>
      {comparison && !comparison.incomplete && differs(comparison) ? <div><dt>Ricostruito dall'origine a quella data</dt><dd className="figure">{formatCurrency(comparison.calculated_balance)} · scarto {formatSignedCurrency(comparison.difference)}</dd></div> : null}
      <div><dt>Ricostruito dall'app al {formatDate(asOf)}</dt><dd className="figure">{formatCurrency(workspace.state.balance)} · {plural(after, "evento", "eventi")} {reading ? "dopo la lettura" : "dall'inizio"}</dd></div>
    </dl>
    {!reading ? <p className="tax-hint">Nessuna lettura della banca: il saldo parte {workspace.wallet.confirmed_zero ? "da zero, come confermato nello zainetto" : "da un saldo ancora da impostare"}. Inserisci il prospetto delle minus della banca per confrontarlo.</p>
      : months >= 12 ? <p className="tax-hint">L'ultima lettura ha {months} mesi. Confronta il saldo di oggi con il prospetto delle minus della banca e inserisci una nuova lettura: diventa il riferimento per gli eventi successivi.</p>
        : <p className="small muted">Lettura recente{daysBetween(reading.as_of, asOf) > 0 ? ` (${daysBetween(reading.as_of, asOf)} giorni fa)` : ""}. Le letture si gestiscono nella scheda <button type="button" className="link-action" onClick={() => onTab("wallet")}>Zainetto</button>.</p>}
  </Card>;
}

const differs = (comparison: { difference: number }) => Math.abs(comparison.difference) >= 0.005;
