import "../styles/fiscal-display.css";
import { formatCurrency, formatNumber } from "../lib/format";
import type { TaxEvent } from "../types/tax";

export function lossLabel(event: Pick<TaxEvent, "loss_components">) {
  return event.loss_components?.fees && event.loss_components.result === 0 ? "Minus da commissioni" : "Minus generate";
}

export default function TaxLossExplanation({ event }: { event: TaxEvent }) {
  const share = event.taxable_share;
  if (!event.generated && share == null) return null;
  const parts = event.loss_components;
  const weighting = event.unweighted_fees
    ? "Per un fondo entrano intere, come nelle contabili Fineco."
    : "Come la perdita, sono ponderate per la quota di titoli di Stato del fondo.";
  return <div className="tax-loss-explanation">
    {share != null && <p>Quota imponibile (LIE) dalla contabile: {formatNumber(share, 3)}%. L’imposta è il 26% del guadagno per questa quota, e la perdita entra nello zainetto per la stessa quota.</p>}
    {!event.generated ? null : parts ? <>
      {parts.result > 0 && <p>Minus dal risultato fiscale: <span className="tax-money">{formatCurrency(parts.result)}</span> (importo riconosciuto nello zainetto).</p>}
      {parts.fees > 0 && <p>Minus da commissioni: <span className="tax-money">{formatCurrency(parts.fees)}</span>. Gli oneri dell’ETF/fondo generano una minus separata anche in caso di guadagno e non riducono il reddito di capitale tassato. Comprendono le commissioni dell’operazione e l’eventuale quota di quelle d’acquisto. {weighting}</p>}
      {event.document_loss != null && <p>Minus come da contabile della banca.</p>}
    </> : <p>Minus generate: <span className="tax-money">{formatCurrency(event.generated)}</span>. La scomposizione non è disponibile per questo evento storico.</p>}
  </div>;
}
