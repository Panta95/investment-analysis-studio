import { Link } from "react-router-dom";
import { formatCurrency, formatDate, formatPercent } from "../lib/format";
import { fiscalIncomplete, fiscalStatus, settlementLabel } from "../lib/fiscalDisplay";
import type { Transaction } from "../types/wealth";
import TaxLossExplanation, { lossLabel } from "./TaxLossExplanation";
import "../styles/fiscal-display.css";

export default function TransactionFiscalCell({ transaction: t, portfolioId }: { transaction: Transaction; portfolioId?: string }) {
  const e = t.fiscal;
  const link = `/tax?portfolio=${portfolioId ?? t.portfolio_id}`;
  const included = t.tax > 0 || t.tax_source === "manual" || t.tax_source === "document";
  if (!e) {
    if (included) return <div className="transaction-fiscal"><strong className="tax-money">Imposta {formatCurrency(t.tax, t.tax_currency)}</strong><span className="compact-meta">Inclusa nell’operazione</span><details><summary>Dettaglio fiscale</summary><p>Ritenuta già compresa nel flusso dell’operazione.</p><Link to={link}>Apri registro fiscale</Link></details></div>;
    if (["buy", "split", "transfer_in"].includes(t.type)) return <>—</>;
    return <div className="transaction-fiscal"><span>Imposta non calcolata</span><Link to={link}>Controlla la fiscalità</Link></div>;
  }
  const incomplete = fiscalIncomplete(e);
  return <div className="transaction-fiscal">
    <strong className={incomplete ? "" : "tax-money"}>{incomplete ? "Imposta da verificare" : <>Imposta {formatCurrency(e.operative_tax)}</>}</strong>
    <span className="compact-meta">{fiscalStatus(e)}</span>
    {e.generated > 0 && <span className="compact-meta">{lossLabel(e)} <span className="tax-money">{formatCurrency(e.generated)}</span></span>}
    {e.used > 0 && <span className="compact-meta">Minus compensate <span className="tax-money">{formatCurrency(e.used)}</span></span>}
    <details>
      <summary>Dettaglio fiscale</summary>
      <div className="fiscal-detail-body">
        {incomplete && <p className="warning-banner">Calcolo o addebito incompleto: verifica gli avvisi nel registro fiscale.</p>}
        {(incomplete || e.tax !== e.operative_tax) && <p>Imposta calcolata: <span className="tax-money">{formatCurrency(e.tax)}</span>. Imposta operativa{incomplete ? " parziale" : ""}: <span className="tax-money">{formatCurrency(e.operative_tax)}</span>.</p>}
        <p>Risultato fiscale: <span className="tax-money">{formatCurrency(e.fiscal_result)}</span> · aliquota {formatPercent(e.rate, 2)}.</p>
        <p>Ritenuta inclusa nell’operazione: <span className="tax-money">{formatCurrency(e.recorded_tax)}</span>.</p>
        <TaxLossExplanation event={e} />
        {e.settlement_details?.map(s => <div className="fiscal-payment" key={s.id}>
          <p>{settlementLabel(s)} · {formatDate(s.payment_date)}{s.amount != null && <> · quota operazione <span className="tax-money">{formatCurrency(s.amount)}</span></>}{s.verified && " · Verificata sulla banca"}</p>
          {s.account_id && <Link to={`/accounts/${s.account_id}`}>Apri conto</Link>}
        </div>)}
        {e.profile?.provisional && <p className="warning-banner">Aliquota provvisoria: manca un periodo fiscale aggiornato.</p>}
        {e.warnings.map((w, i) => <p className="warning-banner" key={i}>{w}</p>)}
        <p>Il flusso operazione comprende le ritenute incluse. Gli addebiti separati sono movimenti distinti sul conto. “Contabilizzato” indica la registrazione nell’app, non la verifica sulla banca.</p>
        <Link to={link}>Apri registro fiscale</Link>
      </div>
    </details>
  </div>;
}
