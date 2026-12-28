import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { previewOperationTax } from "../api/tax";
import { useHistoryVersion } from "../history/HistoryProvider";
import { formatCurrency } from "../lib/format";
import type { OperationTaxPreview as Preview } from "../types/tax";
import type { TransactionCreatePayload } from "../types/wealth";
import "../styles/tax.css";
import { lossLabel } from "./TaxLossExplanation";

export default function OperationTaxPreview({ transactions, replaceIds = [], fiscalDates = [] }: { transactions: TransactionCreatePayload[]; replaceIds?: string[]; fiscalDates?: (string | null)[] }) {
  const { portfolioId } = useParams();
  const [result, setResult] = useState<Preview>(); const [error, setError] = useState("");
  const version = useHistoryVersion();
  const key = JSON.stringify({ transactions, replaceIds, fiscalDates });
  useEffect(() => {
    let live = true; setResult(undefined); setError("");
    if (!portfolioId || !transactions.length) return;
    const timer = setTimeout(() => { void previewOperationTax(portfolioId, transactions, replaceIds, fiscalDates).then(value => { if (live) setResult(value); }).catch(e => { if (live) setError(e.message); }); }, 300);
    return () => { live = false; clearTimeout(timer); };
  }, [portfolioId, key, version]);
  if (!transactions.length) return null;
  return <aside className="tax-operation-preview" aria-label="Anteprima fiscale"><strong>Effetto fiscale</strong>
    {error ? <p role="status">Anteprima non disponibile: {error}</p> : !result ? <p role="status">Calcolo fiscale…</p> : <>
      {!result.automatic && <p><strong>Calcolo automatico non attivo.</strong> <Link to={`/tax?portfolio=${portfolioId}`}>Configura e attiva in Fiscalità</Link>.</p>}
      {!result.configured ? <p>Configura lo zainetto per calcolare imposte e compensazioni.</p> : <>
        {result.events.map(e => <p key={e.id}>Risultato fiscale {formatCurrency(e.fiscal_result)}{e.generated > 0 && <> · {lossLabel(e)} {formatCurrency(e.generated)}</>}{e.used > 0 && <> · minus compensate {formatCurrency(e.used)}</>} · imposta calcolata <strong>{formatCurrency(e.tax)}</strong> ({e.rate}%).</p>)}
        {!result.events.length && <p>L’operazione aggiorna il costo e le quantità per i successivi calcoli fiscali.</p>}
        {result.incomplete && <p className="warning-banner">Calcolo incompleto: controlla dati iniziali e profili.</p>}
        <p className="compact-meta">{result.automatic ? "Gli addebiti separati saranno aggiornati automaticamente alla registrazione." : "Calcolo in anteprima: attiva gli addebiti automatici nella pagina Fiscalità."} Le ritenute già incluse nell’operazione non vengono addebitate due volte.</p>
      </>}
      {result.warnings.length > 0 && <details><summary>Avvisi fiscali</summary><ul>{result.warnings.map(w => <li key={w}>{w}</li>)}</ul></details>}
    </>}
    <Link to={`/tax?portfolio=${portfolioId}`}>Apri fiscalità del portafoglio</Link>
  </aside>;
}
