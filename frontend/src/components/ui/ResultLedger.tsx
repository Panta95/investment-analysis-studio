import type { ReactNode } from "react";

import { formatCurrency, signOf } from "../../lib/format";
import { DeltaChip, SignedFigure } from "./Figure";

/** Le voci del risultato, come le danno i totali del backend. */
interface ResultFigures {
  /** null quando la valorizzazione è incompleta: niente cifra inventata. */
  unrealized?: number | null;
  unrealizedPct?: number | null;
  costBasis?: number | null;
  /** Realizzato netto dalle vendite (imposte già tolte). */
  sales: number;
  /** Cedole incassate, nette di ritenuta. */
  coupons: number;
  /** Rateo netto pagato comprando obbligazioni (meno quello incassato vendendo):
   *  si sottrae alle cedole, che lo restituiscono allo stacco successivo. */
  accrued?: number;
  dividends: number;
  total?: number | null;
  taxesPaid?: number | null;
  taxesPending?: number | null;
}

const cents = (value: number) => Math.round(value * 100) / 100;

/**
 * Divide i proventi dei totali in cedole incassate, rateo e dividendi. Il
 * backend mette le cedole dentro `dividends`; il rateo pagato all'acquisto sta
 * a parte e torna con la prima cedola: tenerlo in una riga sua evita che le
 * cedole sembrino negative quando un'obbligazione non ne ha ancora staccate.
 */
export function splitIncome(totals: { dividends: number; coupons?: number; accrued_interest?: number }) {
  const coupons = totals.coupons ?? 0;
  const accrued = totals.accrued_interest ?? 0;
  return {
    coupons: cents(coupons),
    accrued: cents(accrued),
    dividends: cents(totals.dividends - coupons),
    /** Cedole meno rateo: il contributo delle obbligazioni al realizzato. */
    couponsNet: cents(coupons - accrued)
  };
}

/** L'etichetta della riga del rateo: pagato comprando o incassato vendendo. */
export const accruedLabel = (accrued: number) => accrued >= 0 ? "Rateo pagato all'acquisto" : "Rateo incassato alla vendita";
export const ACCRUED_HINT = "Il rateo pagato comprando un'obbligazione è la parte della cedola maturata prima dell'acquisto: torna con la cedola successiva.";

/**
 * Il risultato scritto come un estratto conto: il non realizzato in evidenza,
 * su fondo verde o rosso; poi il realizzato netto voce per voce (vendite,
 * cedole, dividendi); poi il risultato complessivo; in fondo le imposte.
 */
export default function ResultLedger({ figures, title = "Risultato degli investimenti", extra }: {
  figures: ResultFigures;
  title?: ReactNode;
  /** Una riga in più sotto il totale (es. il confronto con un PAC). */
  extra?: ReactNode;
}) {
  const accrued = figures.accrued ?? 0;
  const realized = cents(figures.sales + figures.coupons - accrued + figures.dividends);
  const tone = signOf(figures.unrealized);
  return <article className="card ledger" aria-label={typeof title === "string" ? title : undefined}>
    <span className="label">{title}</span>
    <div className={`ledger-unrealized ledger-${tone}`}>
      <span className="small muted">Non realizzato</span>
      <div className="ledger-line">
        <SignedFigure value={figures.unrealized} size="xl" />
        {figures.unrealized != null ? <DeltaChip value={figures.unrealizedPct} big /> : null}
      </div>
      {figures.costBasis != null ? <span className="small muted">sul carico di <span className="figure">{formatCurrency(figures.costBasis)}</span></span> : null}
      {figures.unrealized == null ? <span className="small muted">valorizzazione incompleta: manca il prezzo o il cambio di qualche posizione</span> : null}
    </div>
    <div className="ledger-row ledger-sub"><span>Realizzato netto</span><SignedFigure value={realized} /></div>
    <div className="ledger-row ledger-indent"><i className="legend-dot" style={{ background: "var(--seq-5)" }} />Vendite di strumenti<span className="figure">{formatCurrency(figures.sales)}</span></div>
    <div className="ledger-row ledger-indent"><i className="legend-dot" style={{ background: "var(--seq-3)" }} />{accrued ? "Cedole incassate" : "Cedole"}<span className="figure">{formatCurrency(figures.coupons)}</span></div>
    {accrued ? <div className="ledger-row ledger-indent" title={ACCRUED_HINT}><i className="legend-dot legend-dot-hollow" style={{ borderColor: "var(--seq-3)" }} />{accruedLabel(accrued)}<span className="figure">{formatCurrency(-accrued)}</span></div> : null}
    <div className="ledger-row ledger-indent"><i className="legend-dot" style={{ background: "var(--seq-1)" }} />Dividendi<span className="figure">{formatCurrency(figures.dividends)}</span></div>
    <div className="ledger-row ledger-total"><span>Risultato complessivo</span><SignedFigure value={figures.total} /></div>
    {extra}
    {figures.taxesPaid != null || figures.taxesPending ? <span className="small muted ledger-note">
      Importi netti{figures.taxesPaid != null ? <>: imposte trattenute <span className="figure">{formatCurrency(figures.taxesPaid)}</span></> : null}
      {figures.taxesPending ? <> · da addebitare <span className="figure">{formatCurrency(figures.taxesPending)}</span></> : null}
    </span> : null}
  </article>;
}
