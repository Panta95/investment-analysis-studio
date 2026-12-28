import { useEffect, useRef, useState } from "react";
import TransactionFiscalCell from "../../components/TransactionFiscalCell";
import SearchableSelect from "../../components/SearchableSelect";
import { invalidPeriod, ledgerQuery, type TransactionFilters } from "../../api/ledgerFilters";
import { errorMessage } from "../../lib/format";
import { ScrollBox } from "../../components/CollapsiblePanel";
import type { ReactNode } from "react";
import { MoreMenu } from "../../components/ui/Menu";
import { formatSignedCurrency } from "../../lib/format";
import { listTransactions, transactionsExportUrl } from "../../api/transactions";
import { formatCurrency, formatDate, formatNumber, formatPrice } from "../../lib/format";
import { transactionTypeLabel } from "../../lib/labels";
import type { Transaction, TransactionType } from "../../types/wealth";

interface Props {
  transactions: Transaction[];
  loading: boolean;
  portfolioId: string | undefined;
  startEdit: (transaction: Transaction, repeat?: boolean) => void;
  saving: boolean;
  canDelete: boolean;
  removeTransaction: (transaction: Transaction) => Promise<void>;
  /** I comandi a destra della barra: importa e nuova operazione. */
  actions?: ReactNode;
  /** Strumento da filtrare all'apertura ("Tutte" dal dettaglio di una posizione). */
  initialCardId?: string;
}

function TransactionHistoryContent({
  transactions,
  loading,
  portfolioId,
  startEdit,
  saving,
  canDelete,
  removeTransaction,
  actions,
  initialCardId
}: Props) {
  const initial: TransactionFilters = initialCardId ? { cardId: initialCardId } : {};
  const [draft, setDraft] = useState<TransactionFilters>(initial);
  const [applied, setApplied] = useState<TransactionFilters>(initial);
  const [filtered, setFiltered] = useState<Transaction[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const appliedRef = useRef(applied);
  const active = ledgerQuery(applied).size > 0;
  const visible = active ? filtered ?? [] : transactions;
  const options = [...new Map(transactions.map(t => [t.card_id, {
    value: t.card_id, label: t.card_name ?? t.card_id,
    detail: [t.canonical_symbol, t.isin].filter(Boolean).join(" · ")
  }])).values()].sort((a, b) => a.label.localeCompare(b.label, "it"));

  async function search(filters: TransactionFilters) {
    if (invalidPeriod(filters)) { setError("La data iniziale deve precedere o coincidere con quella finale."); return; }
    const ticket = ++sequence.current;
    setError("");
    if (!ledgerQuery(filters).size) {
      appliedRef.current = {}; setApplied({}); setFiltered(null); setSearching(false); return;
    }
    if (!portfolioId) return;
    setSearching(true);
    try {
      const result = await listTransactions(portfolioId, filters);
      if (ticket !== sequence.current) return;
      appliedRef.current = filters; setApplied(filters); setFiltered(result.results);
    } catch (reason) {
      if (ticket === sequence.current) setError(errorMessage(reason));
    } finally {
      if (ticket === sequence.current) setSearching(false);
    }
  }
  useEffect(() => {
    void search(appliedRef.current);
    return () => { sequence.current++; };
  }, [transactions, portfolioId]);

  const busy = loading || saving || searching;
  return (
    <section className="card ledger-card" aria-label="Registro delle operazioni">
      <div className="card-head">
        <h2>Registro operazioni</h2>
        <div className="card-aside ledger-actions">
          {portfolioId && transactions.length ? <a className="button button-quiet" href={transactionsExportUrl(portfolioId, active ? applied : undefined)}>{active ? "Esporta i filtrati" : "Esporta"}</a> : null}
          {actions}
        </div>
      </div>
      <form className="ledger-toolbar" aria-label="Filtri registro operazioni" onSubmit={event => { event.preventDefault(); void search(draft); }}>
        <label className="ledger-search"><span className="sr-only">Cerca operazioni</span><input type="search" aria-label="Cerca operazioni" maxLength={160} placeholder="Cerca per strumento, ISIN o nota" value={draft.query ?? ""} onChange={event => setDraft({ ...draft, query: event.target.value })} /></label>
        <SearchableSelect label="Strumento nel registro" value={draft.cardId ?? ""} options={[{ value: "", label: "Tutti gli strumenti" }, ...options]} onChange={cardId => setDraft({ ...draft, cardId })} />
        <label className="select-compact"><span className="sr-only">Tipo operazione</span><select aria-label="Tipo operazione" value={draft.transactionType ?? ""} onChange={event => setDraft({ ...draft, transactionType: event.target.value as TransactionType | "" })}>
          <option value="">Tutti i tipi</option>{(["buy", "sell", "redemption", "dividend", "split", "transfer_in"] as TransactionType[]).map(type => <option key={type} value={type}>{transactionTypeLabel(type)}</option>)}
        </select></label>
        <label className="ledger-date"><span>Dal</span><input type="date" aria-label="Dal" value={draft.dateFrom ?? ""} onChange={event => setDraft({ ...draft, dateFrom: event.target.value })} /></label>
        <label className="ledger-date"><span>Al</span><input type="date" aria-label="Al" value={draft.dateTo ?? ""} onChange={event => setDraft({ ...draft, dateTo: event.target.value })} /></label>
        <button className="button button-small" type="submit" disabled={loading || saving}>Filtra</button>
        {active || ledgerQuery(draft).size ? <button className="link-action" type="button" onClick={() => { setDraft({}); void search({}); }}>Azzera filtri</button> : null}
      </form>
      {error && <p className="error-banner" role="alert">{error}</p>}
      <ScrollBox scrollId="transaction-history-1" className="table-scroll" label="Registro operazioni">
        <table className="data-table ledger-table">
          <thead>
            <tr>
              <th>Data</th>
              <th>Tipo</th>
              <th>Strumento</th>
              <th className="num">Quantità</th>
              <th className="num">Prezzo</th>
              <th className="num">Commissioni</th>
              <th className="num">Imposte</th>
              <th className="num">Flusso</th>
              <th aria-label="Azioni" />
            </tr>
          </thead>
          <tbody>
            {visible.map((transaction) => (
              <tr key={transaction.id} data-transaction-id={transaction.id}>
                <td className="num-left figure">{formatDate(transaction.trade_date)}</td>
                <td><span className={`op-type op-${transaction.type}`}>{transactionTypeLabel(transaction.type, transaction.instrument_type)}</span></td>
                <td className="cell-clip" title={transaction.card_name ?? undefined}>
                  <span className="row-name">{transaction.card_name ?? transaction.card_id}</span>
                  <span className="sub">{[transaction.canonical_symbol, transaction.note].filter(Boolean).join(" · ")}</span>
                  {transaction.original_listing && <span className="sub">Listing originario: {transaction.original_listing.yahoo_symbol || transaction.original_listing.name} · {transaction.original_listing.exchange} · {transaction.original_listing.currency}</span>}
                </td>
                <td className="num">
                  {transaction.type === "split"
                    ? `×${formatNumber(transaction.split_ratio, 4)}`
                    : transaction.quantity == null ? "—" : formatNumber(transaction.quantity, 4)}
                </td>
                <td className="num">
                  {/* Prezzo e importo nella valuta del titolo: in euro sarebbe un numero mai scritto. */}
                  {transaction.type === "dividend"
                    ? formatCurrency(transaction.amount, transaction.currency ?? "EUR")
                    : transaction.price == null ? "—" : formatPrice(transaction.price)}
                  {transaction.accrued_interest ? <span className="sub">rateo {formatCurrency(transaction.accrued_interest, transaction.currency ?? "EUR")}</span> : null}
                </td>
                <td className="num">{transaction.fees ? formatCurrency(transaction.fees, transaction.fees_currency) : "—"}</td>
                <td className="num"><TransactionFiscalCell transaction={transaction} portfolioId={portfolioId} /></td>
                <td className="num">
                  {/* Un trasferimento non è passato da questo conto: è capitale investito, non un flusso. */}
                  <b>{transaction.type === "split" ? "—" : formatSignedCurrency(transaction.amount_eur)}</b>
                  {transaction.type === "transfer_in" ? <span className="sub">non tocca il conto</span> : null}
                  {transaction.settlement_currency && transaction.settlement_currency !== "EUR" && transaction.settlement_amount != null
                    ? <span className="sub">{formatSignedCurrency(transaction.settlement_amount, transaction.settlement_currency)} sulla sezione</span> : null}
                </td>
                <td className="chev-cell">
                  <MoreMenu label={`Azioni · ${transactionTypeLabel(transaction.type)} del ${formatDate(transaction.trade_date)}`} items={[
                    { label: "Modifica", icon: "edit", disabled: busy, onSelect: () => startEdit(transaction) },
                    { label: "Ripeti operazione", icon: "redo", disabled: busy, onSelect: () => startEdit(transaction, true) },
                    ...(canDelete ? [{ label: "Elimina", icon: "x" as const, danger: true, separated: true, disabled: busy, onSelect: () => void removeTransaction(transaction) }] : [])
                  ]} />
                </td>
              </tr>
            ))}
            {!visible.length && !loading && !searching ? (
              <tr><td colSpan={9} className="empty-state">{transactions.length ? "Nessuna operazione corrisponde ai filtri." : "Nessuna operazione registrata: inizia da \"Nuova operazione\" o importa un estratto."}</td></tr>
            ) : null}
          </tbody>
        </table>
      </ScrollBox>
      <p className="small muted ledger-count" role="status">{loading || searching ? "Caricamento…" : `${visible.length} di ${transactions.length} operazioni · dalla più recente`}</p>
    </section>
  );
}

export default function TransactionHistory(props: Props) {
  return <TransactionHistoryContent key={props.portfolioId} {...props} />;
}
