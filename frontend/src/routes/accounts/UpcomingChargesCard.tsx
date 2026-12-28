import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { getUpcomingCharges } from "../../api/accounts";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { formatCurrency, formatDate, formatInteger } from "../../lib/format";
import type { AccountSummary, StampDutyEstimate, UpcomingChargesResponse } from "../../types/wealth";

const PERIODS: Record<StampDutyEstimate["period"], string> = { quarterly: "trimestre", semiannual: "semestre", annual: "anno" };

/**
 * I prossimi addebiti del conto, sopra i movimenti: le imposte che lo zainetto
 * ha già calcolato e non ancora addebitato, e il bollo stimato del periodo, con
 * il confronto con il saldo di oggi. Compare solo se c'è qualcosa da mostrare:
 * un conto senza zainetto automatico e senza bollo impostato non lo vede.
 */
export default function UpcomingChargesCard({ account, version }: { account: AccountSummary; version: number }) {
  const [data, setData] = useState<UpcomingChargesResponse | null>(null);
  useEffect(() => {
    let alive = true;
    getUpcomingCharges(account.id).then((result) => { if (alive) setData(result); }, () => { if (alive) setData(null); });
    return () => { alive = false; };
  }, [account.id, version]);

  if (!data || (!data.charges.length && !data.stamp_duty && !data.automatic_tax)) return null;
  const stamp = data.stamp_duty;
  return <Card title="Prossimi addebiti" className="upcoming-charges" aside={data.shortfall
    ? <Pill tone="loss">mancano {formatCurrency(data.shortfall.amount, account.currency)} entro il {formatDate(data.shortfall.date)}</Pill>
    : data.charges.length ? <Pill tone="measured">coperti dal saldo</Pill> : null}>
    {data.charges.length ? <div className="table-wrap"><table className="data-table">
      <thead><tr><th>Data attesa</th><th>Addebito</th><th className="num">Importo</th></tr></thead>
      <tbody>
        {data.charges.map((charge, index) => <tr key={`${charge.kind}-${charge.date}-${index}`}>
          <td className="figure">{charge.estimated ? "circa " : ""}{formatDate(charge.date)}</td>
          <td>{charge.label}{charge.detail ? <span className="sub">{charge.detail}</span> : null}</td>
          <td className="num figure">{formatCurrency(charge.amount, account.currency)}</td>
        </tr>)}
      </tbody>
      <tfoot><tr>
        <td colSpan={2}>Totale, contro un saldo di {formatCurrency(data.balance, account.currency)}</td>
        <td className="num figure"><b>{formatCurrency(data.total, account.currency)}</b></td>
      </tr></tfoot>
    </table></div> : <p className="small muted">Nessuna imposta da addebitare.</p>}
    {stamp ? <p className="small muted">
      Bollo del {PERIODS[stamp.period]} {formatDate(stamp.start)} – {formatDate(stamp.end)} ({formatInteger(stamp.days)} giorni):
      {" "}0,20% annuo su {formatCurrency(stamp.securities_value, account.currency)} di titoli = {formatCurrency(stamp.securities_amount, account.currency)}
      {stamp.fixed_amount ? <>, più {formatCurrency(stamp.fixed_amount, account.currency)} di quota fissa del conto</> : null}.
      {" "}È una stima sul valore di oggi: la banca usa quello di fine periodo. Il bollo vero si registra quando arriva.
    </p> : null}
    <p className="small muted">
      {data.automatic_tax
        ? "Le imposte sulle plusvalenze di azioni ed ETC arrivano a fine mese successivo; quelle degli ETF due giorni dopo la vendita. "
        : null}
      Per l'imposta di una vendita che stai valutando c'è il <Link to="/tax?tab=simulator">simulatore della Fiscalità</Link>.
      {stamp ? null : <> Il bollo si stima attivandolo nelle <Link to="?tab=settings">impostazioni del conto</Link>.</>}
    </p>
  </Card>;
}
