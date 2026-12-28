import { Fragment, useEffect, useState, type FormEvent } from "react";

import { listMovements } from "../../api/accounts";
import { updateTaxSettlement } from "../../api/tax";
import DecimalField from "../../components/DecimalField";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { useHistory } from "../../history/HistoryProvider";
import { downloadText, toCsv } from "../../lib/downloads";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatSignedCurrency, plural } from "../../lib/format";
import { taxNumber } from "../../lib/tax";
import type { TaxSettlement, TaxWorkspace } from "../../types/tax";
import type { Movement } from "../../types/wealth";
import { cents, eventLabel, settlementKind, settlementStateLabel, settlementTone } from "./model";

type Status = "" | "pending" | "booked" | "inline" | "suspended";
const STATUSES: { value: Status; label: string }[] = [
  { value: "", label: "Tutti gli stati" },
  { value: "pending", label: "Da addebitare" },
  { value: "booked", label: "Contabilizzati" },
  { value: "inline", label: "Nell'operazione" },
  { value: "suspended", label: "Sospesi" },
];

const matches = (settlement: TaxSettlement, status: Status) => !status
  || (status === "inline" ? settlement.inline : !settlement.inline && settlement.status === status);

/**
 * Le imposte in una tabella per anno di pagamento, con il totale dell'anno. Le
 * ritenute già nell'operazione restano in grigio e senza comandi; gli addebiti
 * separati si correggono o si verificano nel pannello laterale.
 */
export default function SettlementsTab({ workspace, highlight, onChanged }: {
  workspace: TaxWorkspace;
  /** L'addebito da mostrare, arrivando da un movimento del conto. */
  highlight?: string | null;
  onChanged: (message: string) => Promise<void>;
}) {
  const ledger = workspace.ledger;
  const history = useHistory();
  const [status, setStatus] = useState<Status>("");
  const [editing, setEditing] = useState<TaxSettlement | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const events = new Map(ledger.state.events.map((event) => [event.id, event]));
  const quantities = new Map(workspace.transactions.map((item) => [item.id, item.quantity]));
  const shown = [...ledger.settlements].filter((item) => matches(item, status)).reverse();
  const years = [...new Set(shown.map((item) => item.payment_date.slice(0, 4)))];
  const editable = ledger.automatic;

  useEffect(() => {
    if (!highlight) return;
    const node = document.getElementById(`settlement-${highlight}`);
    node?.scrollIntoView({ block: "center" });
    node?.focus({ preventScroll: true });
  }, [highlight]);

  function operation(settlement: TaxSettlement) {
    const parts = Object.keys(settlement.parts).map((id) => events.get(id)).filter((item) => item != null);
    if (parts.length !== 1) return plural(parts.length, "operazione", "operazioni");
    const event = parts[0]!;
    const quantity = quantities.get(event.id);
    return `${eventLabel(event)} ${event.card_name}${quantity && event.type !== "dividend" ? ` · ${formatNumber(quantity, quantity % 1 ? 4 : 0)} ${event.instrument_type === "bond" ? "nominali" : "quote"}` : ""}`;
  }

  async function markVerified(settlement: TaxSettlement) {
    setBusy(true);
    setError("");
    try {
      await updateTaxSettlement(settlement.wallet_id, settlement.id, {
        expected_revision: settlement.revision,
        amount: settlement.manual_amount ?? null,
        payment_date: settlement.manual_date ?? null,
        linked_movement_id: settlement.linked_movement_id,
        note: settlement.note,
        verified: true,
      });
      await onChanged("Addebito segnato come verificato.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  function exportCsv() {
    const lines: (string | number)[][] = [["Data", "Imposta", "Operazione", "Importo", "Calcolato", "Stato", "Verificata", "Nota"]];
    for (const item of shown) lines.push([item.payment_date, settlementKind(item), operation(item), item.amount, item.calculated_amount, settlementStateLabel(item), item.verified ? "sì" : "", item.note]);
    downloadText(toCsv(lines, { separator: ";", bom: true }), "imposte-e-addebiti.csv", "text/csv;charset=utf-8");
  }

  function menu(settlement: TaxSettlement): MenuItem[] {
    const blocked = history.busy || history.stale || busy;
    return [
      ...(editable ? [{ label: "Correggi o verifica", icon: "edit" as const, disabled: blocked, onSelect: () => setEditing(settlement) }] : []),
      ...(settlement.movement_id && settlement.account_id ? [{ label: "Apri il conto", icon: "external" as const, to: `/accounts/${settlement.account_id}` }] : []),
      ...Object.keys(settlement.parts).map((id) => events.get(id)).filter((item) => item != null).slice(0, 3).map((event) => ({
        label: `Apri l'operazione · ${event!.card_name}`, icon: "external" as const, to: `/portfolios/real/${event!.portfolio_id}?tab=transactions&transaction=${event!.id}`
      })),
    ];
  }

  return <Card title="Imposte e addebiti" className="tax-settlements" aside={<>
    <label className="select-compact"><span className="sr-only">Stato</span>
      <select aria-label="Stato delle imposte" value={status} onChange={(event) => setStatus(event.target.value as Status)}>
        {STATUSES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
      </select></label>
    <button type="button" className="button" disabled={!shown.length} onClick={exportCsv}><Icon name="download" />Esporta CSV</button>
  </>}>
    <p className="small muted tax-intro">Una riga per imposta. Le ritenute già comprese nell'operazione sono in grigio: non muovono il conto a parte. Gli addebiti separati incidono sul conto alla loro data{editable ? "" : ", quando gli addebiti automatici sono attivi"}. <b>Verificata</b> è un tuo controllo con la banca e non serve per contabilizzare.</p>
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    <div className="table-wrap"><table className="data-table tax-settlements-table" aria-label="Addebiti fiscali">
      <thead><tr>
        <th>Data</th><th>Imposta</th><th>Operazione</th><th className="num">Importo</th>
        <th className="num">Calcolato<span className="sub">se diverso</span></th><th>Stato</th><th>Verifica</th><th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {years.map((year) => {
          const items = shown.filter((item) => item.payment_date.startsWith(year));
          const counted = items.filter((item) => item.status !== "suspended");
          const total = cents(counted.reduce((sum, item) => sum + item.amount, 0));
          const gain = cents(counted.filter((item) => !item.inline && item.kind === "diverse").reduce((sum, item) => sum + item.amount, 0));
          return <Fragment key={year}>
            <tr className="group-row">
              <td colSpan={3}>{year}<span className="sub">{plural(counted.length, "imposta", "imposte")} · capital gain {formatCurrency(gain)}</span></td>
              <td className="num figure">{formatCurrency(total)}</td>
              <td colSpan={4} />
            </tr>
            {items.map((settlement) => <tr key={settlement.id} id={`settlement-${settlement.id}`} tabIndex={-1}
              className={`${settlement.inline ? "tax-quiet-row" : ""}${highlight === settlement.id ? " tax-highlight" : ""}`.trim() || undefined}>
              <td className="figure">{formatDate(settlement.payment_date)}</td>
              <td><b>{settlementKind(settlement)}</b>
                {settlement.linked_movement_id ? <span className="sub">collegata a un movimento del conto</span>
                  : settlement.source === "manual" ? <span className="sub">importo o data corretti a mano</span> : null}</td>
              <td>{operation(settlement)}</td>
              <td className="num figure">{formatCurrency(settlement.amount)}</td>
              <td className="num">{Math.abs(settlement.difference) >= 0.005
                ? <><span className="figure">{formatCurrency(settlement.calculated_amount)}</span><span className="sub">{formatSignedCurrency(settlement.difference)}</span></>
                : <span className="muted">—</span>}</td>
              <td><Pill tone={settlementTone(settlement)}>{settlementStateLabel(settlement)}</Pill></td>
              <td>{settlement.inline ? null : settlement.verified
                ? <span className="tax-verified"><Icon name="ok" size={14} />Verificata</span>
                : editable ? <button type="button" className="link-action" disabled={busy || history.busy} onClick={() => void markVerified(settlement)}>Segna verificata</button> : null}</td>
              <td className="row-menu-cell">{settlement.inline ? null : <MoreMenu label={`Azioni · imposta del ${formatDate(settlement.payment_date)}`} items={menu(settlement)} />}</td>
            </tr>)}
          </Fragment>;
        })}
        {!shown.length ? <tr><td colSpan={8} className="empty-state">{status ? "Nessuna imposta in questo stato." : "Nessuna imposta: le vendite in guadagno e i proventi la generano."}</td></tr> : null}
      </tbody>
    </table></div>
    {shown.some((item) => item.status === "suspended" && !item.inline) ? <p className="small warn-text">Un addebito sospeso non è scritto sul conto: controlla profili, conto e operazioni collegate. La correzione resta conservata.</p> : null}
    {editing ? <SettlementPanel settlement={editing} onClose={() => setEditing(null)}
      onSaved={async (text) => { setEditing(null); await onChanged(text); }} /> : null}
  </Card>;
}

/** Correggi o verifica un addebito: importo, data, movimento già presente sul
 *  conto, nota e verifica. Il saldo delle minus non cambia da qui. */
function SettlementPanel({ settlement, onClose, onSaved }: {
  settlement: TaxSettlement;
  onClose: () => void;
  onSaved: (message: string) => Promise<void>;
}) {
  const [amount, setAmount] = useState(String(settlement.amount).replace(".", ","));
  const [day, setDay] = useState(settlement.payment_date);
  const [verified, setVerified] = useState(settlement.verified);
  const [note, setNote] = useState(settlement.note);
  const [linked, setLinked] = useState(settlement.linked_movement_id ?? "");
  const [movements, setMovements] = useState<Movement[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    listMovements(settlement.account_id, { limit: 200 })
      .then((page) => setMovements(page.results.filter((item) => item.amount < 0 && !item.transaction_id && !item.tax_settlement_id && !item.transfer_group)))
      .catch((currentError) => setError(errorMessage(currentError)));
  }, [settlement.account_id]);

  async function save(reset: boolean, event?: FormEvent) {
    event?.preventDefault();
    setBusy(true);
    setError("");
    try {
      await updateTaxSettlement(settlement.wallet_id, settlement.id, {
        expected_revision: settlement.revision,
        reset,
        amount: reset ? null : taxNumber(amount, "Imposta"),
        payment_date: reset ? null : day,
        verified: !reset && verified,
        note,
        linked_movement_id: linked || null,
      });
      await onSaved(reset ? "Addebito riportato al calcolo automatico." : "Addebito corretto.");
    } catch (currentError) {
      setError(errorMessage(currentError));
      setBusy(false);
    }
  }

  return <SidePanel title="Correggi o verifica l'addebito" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={(event) => void save(false, event)}>
      <dl className="recap">
        <div><dt>{settlementKind(settlement)}</dt><dd className="figure">{formatDate(settlement.calculated_date)}</dd></div>
        <div><dt>Calcolato dall'app</dt><dd className="figure">{formatCurrency(settlement.calculated_amount)}</dd></div>
      </dl>
      <fieldset className="form-grid tax-plain-fieldset" disabled={busy}>
        <DecimalField label="Imposta addebitata (€)" name="settlement-amount" value={amount} onChange={setAmount} />
        <label className="field-stack compact-field"><span>Data dell'addebito</span><input type="date" value={day} onChange={(event) => setDay(event.target.value)} /></label>
        <label className="field-stack compact-field tax-wide"><span>Collega un addebito già presente nel conto</span>
          <select value={linked} onChange={(event) => setLinked(event.target.value)}>
            <option value="">Usa il movimento automatico</option>
            {movements.map((item) => <option key={item.id} value={item.id}>{formatDate(item.movement_date)} · {formatCurrency(item.amount)} · {item.description ?? item.category}</option>)}
          </select>
          <small>Collegando un movimento, quello automatico sparisce e valgono importo e data del movimento.</small></label>
        <label className="field-stack compact-field tax-wide"><span>Nota</span><input value={note} maxLength={1000} onChange={(event) => setNote(event.target.value)} /></label>
      </fieldset>
      <label className="check-line"><input type="checkbox" checked={verified} disabled={busy} onChange={(event) => setVerified(event.target.checked)} />Verificata con la banca</label>
      <p className="small muted">La correzione resta conservata nei ricalcoli. Qui non si modifica il saldo delle minus: per quello c'è la rettifica dell'operazione, nello Zainetto.</p>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <div className="panel-form-actions">
        <button type="submit" className="button button-primary" disabled={busy}>Salva correzione</button>
        {settlement.source === "manual" || settlement.verified || settlement.note ? <button type="button" className="button" disabled={busy} onClick={() => void save(true)}>Ripristina calcolo automatico</button> : null}
        <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      </div>
    </form>
  </SidePanel>;
}

