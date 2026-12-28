import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatCurrency, formatDate, formatNumber, plural } from "../../lib/format";
import type { CurrencyHolding } from "../../types/wealth";

/**
 * La giacenza in valuta anno per anno: sopra 51.645,69 € per sette giorni
 * lavorativi continui (al cambio di inizio anno) le plusvalenze da cessione di
 * valuta diventano redditi diversi. L'app verifica la soglia, non calcola le
 * plusvalenze.
 */
export default function CurrencyHoldingCard({ holding }: { holding: CurrencyHolding }) {
  if (!holding.years.length) return null;
  const years = [...holding.years].reverse();
  return <Card title="Giacenza in valuta" aside={<GuideHelp topic="giacenza-valuta" />}>
    <p className="small muted">
      Somma dei conti in valuta ({holding.accounts.join(", ")}) al cambio di inizio anno, ogni giorno lavorativo.
      Le plusvalenze su cambi sono tassabili solo negli anni in cui supera {formatCurrency(holding.threshold_eur)} per
      almeno {holding.required_days} giorni lavorativi continui (art. 67, c. 1-ter TUIR).
    </p>
    <div className="table-wrap"><table className="data-table currency-holding-table">
      <thead><tr>
        <th>Anno</th><th>Cambio al 1° gennaio</th><th className="num">Giacenza massima</th>
        <th className="num">Giorni continui sopra soglia</th><th>Esito</th>
      </tr></thead>
      <tbody>{years.map((year) => <tr key={year.year}>
        <td className="figure">{year.year}</td>
        <td className="small">{Object.entries(year.rates).map(([currency, rate]) => `1 ${currency} = ${formatNumber(rate, 4)} €`).join(" · ") || "—"}</td>
        <td className="num">{year.missing_rates.length ? "—" : <>{formatCurrency(year.peak_eur)}{year.peak_date ? <span className="sub">il {formatDate(year.peak_date)}</span> : null}</>}</td>
        <td className="num">{year.missing_rates.length ? "—" : year.longest_run_days}</td>
        <td>{year.missing_rates.length
          ? <span className="warn-text">Manca il cambio {year.missing_rates.join(", ")} di inizio anno: aggiorna i cambi.</span>
          : year.exceeded
            ? <><Pill tone="estimate">soglia superata</Pill> <span className="small">dal {formatDate(year.exceeded_from!)} (settimo giorno il {formatDate(year.exceeded_on!)}): le plusvalenze da cessione di valuta dell’anno sono redditi diversi, da valutare in dichiarazione. L’app non le calcola.</span></>
            : <><Pill plain>sotto soglia</Pill> <span className="small muted">{year.longest_run_days ? `al massimo ${plural(year.longest_run_days, "giorno", "giorni")} di fila sopra soglia: ` : ""}le plusvalenze su cambi non sono tassabili.</span></>}
        </td>
      </tr>)}</tbody>
    </table></div>
  </Card>;
}
