import { formatCurrency } from "../lib/format";
import { priceFactor, transactionCashAmount } from "../lib/transactionEntry";
import type { InstrumentCardSummary } from "../types/instrument";
import type { TransactionCreatePayload } from "../types/wealth";

export default function TransactionSummary({ payload, card, valid }: {
  payload: TransactionCreatePayload; card: InstrumentCardSummary | null; valid: boolean;
}) {
  const currency = card?.currency?.toUpperCase() ?? "EUR";
  if (!valid) return <div className="transaction-summary compact-meta">Compila i campi per vedere il riepilogo dell’operazione.</div>;
  if (payload.type === "split") return <div className="transaction-summary">Lo split modifica le quantità e non muove denaro sul conto.</div>;
  const gross = payload.type === "dividend" ? payload.amount!
    : payload.quantity! * payload.price! * priceFactor(card?.instrument_type);
  const total = transactionCashAmount(payload, card);
  const settlement = payload.settlement_currency ?? "EUR";
  const where = settlement === "EUR" ? "sul conto" : `sulla sezione ${settlement}`;
  const transfer = payload.type === "transfer_in";
  const tax = ["sell", "redemption", "dividend"].includes(payload.type);
  return (
    <div className="transaction-summary" aria-label="Riepilogo operazione">
      <dl>
        <div><dt>{payload.type === "dividend" ? "Importo lordo" : transfer ? "Costo di carico" : "Controvalore"}</dt><dd>{formatCurrency(gross, currency)}</dd></div>
        <div><dt>Commissioni</dt><dd>{formatCurrency(payload.fees, payload.fees_currency)}</dd></div>
        {tax ? <div><dt>Imposte / ritenute</dt><dd>{formatCurrency(payload.tax, payload.tax_currency)}</dd></div> : null}
        {card?.instrument_type === "bond" && payload.type !== "dividend" ? (
          <div><dt>Rateo {card.quotation_mode === "dirty" ? "(già nel corso)" : ""}</dt><dd>{formatCurrency(payload.accrued_interest, currency)}</dd></div>
        ) : null}
        <div className="transaction-total"><dt>{transfer ? "Capitale investito" : total == null ? `Totale ${where}` : total < 0 ? `Addebito ${where}` : `Accredito ${where}`}</dt>
          <dd>{total == null ? "Cambio da determinare" : formatCurrency(Math.abs(total), settlement)}</dd></div>
      </dl>
      {settlement !== "EUR" && !transfer ? <p className="compact-meta">Regolata in {settlement}: il saldo della sezione si muove in {settlement}; il controvalore in euro, per rendimento e fisco, usa il cambio dell’operazione o, se lasci 1, quello del giorno.</p> : null}
      {total == null ? <p className="compact-meta">Il cambio storico {currency} → EUR sarà applicato alla registrazione. Inserisci il cambio dell’eseguito per confrontare subito il totale in euro.</p> : null}
      {transfer ? <p className="compact-meta">Il trasferimento in ingresso non muove la liquidità del conto.</p> : null}
    </div>
  );
}
