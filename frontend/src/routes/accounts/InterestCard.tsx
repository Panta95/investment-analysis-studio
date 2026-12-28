import { useEffect, useState } from "react";

import { createMovement, dismissInterestSuggestion } from "../../api/accounts";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { useHistory, useHistoryDraft } from "../../history/HistoryProvider";
import { errorMessage, formatCurrency, formatDate, formatInteger, formatPercent, plural } from "../../lib/format";
import type { InterestSuggestion } from "../../types/wealth";

const round = (value: number) => Math.round(value * 100) / 100;

/**
 * Gli interessi maturati da registrare, in cima ai movimenti. Si conferma il
 * LORDO: è il numero che l'estratto conto dichiara, e da cui la banca sottrae
 * la ritenuta; ritenuta e netto si ricalcolano da lì. In cassa entra il netto.
 */
export default function InterestCard({ accountId, suggestions, onChanged }: {
  accountId: string;
  suggestions: InterestSuggestion[];
  onChanged: (message: string) => void | Promise<void>;
}) {
  const history = useHistory();
  const initial = () => Object.fromEntries(suggestions.map((item) => [item.period_end, String(item.gross_amount)]));
  const [amounts, setAmounts] = useState<Record<string, string>>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { setAmounts(initial()); }, [suggestions]);
  const dirty = suggestions.some((item) => amounts[item.period_end] !== String(item.gross_amount));
  useHistoryDraft("account-interest", dirty, async () => { setAmounts(initial()); });

  async function approve(suggestion: InterestSuggestion) {
    const gross = Number(amounts[suggestion.period_end]);
    if (!Number.isFinite(gross) || gross <= 0) { setError("Inserisci un importo lordo positivo per l'interesse."); return; }
    setBusy(true);
    setError("");
    try {
      // La ritenuta si ricalcola sul lordo confermato, non si copia dalla proposta:
      // se correggi l'importo perché la banca ha fatto diversamente, anche l'imposta è
      // diversa.
      const tax = round(gross * (suggestion.tax_rate / 100));
      await createMovement(accountId, {
        movement_date: suggestion.period_end,
        amount: round(gross - tax),
        tax,
        category: "interessi",
        description: `Interessi ${formatDate(suggestion.period_start)} – ${formatDate(suggestion.period_end)} al ${formatPercent(suggestion.annual_rate, 2)}`
      });
      await onChanged("Interessi registrati.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  async function ignore(suggestion: InterestSuggestion) {
    setBusy(true);
    setError("");
    try {
      await dismissInterestSuggestion(accountId, suggestion.period_end);
      await onChanged("Periodo ignorato: non verrà più proposto.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  const blocked = busy || history.busy || history.stale;
  return <Card title="Interessi maturati da registrare" aside={<Pill tone="estimate">{plural(suggestions.length, "periodo", "periodi")}</Pill>}>
    <p className="small muted interest-note">Stima sulla giacenza di ogni giorno, al tasso del conto: un versamento a metà periodo rende solo per i giorni che restano. Confronta con l'estratto conto e correggi il lordo prima di registrare; in cassa entra il netto. "Ignora" nasconde per sempre il singolo periodo.</p>
    {error ? <div className="error-banner">{error}</div> : null}
    <div className="table-wrap"><table className="data-table">
      <thead><tr>
        <th>Periodo</th><th className="num">Giorni</th><th className="num">Giacenza media</th><th className="num">Lordo</th>
        <th className="num">Ritenuta</th><th className="num">Netto in cassa</th><th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {suggestions.map((suggestion) => {
          const gross = Number(amounts[suggestion.period_end]) || 0;
          const tax = round(gross * (suggestion.tax_rate / 100));
          return <tr key={suggestion.period_end}>
            <td className="figure">{formatDate(suggestion.period_start)} – {formatDate(suggestion.period_end)}</td>
            <td className="num">{formatInteger(suggestion.days)}</td>
            <td className="num">{formatCurrency(suggestion.average_balance, suggestion.currency)}<span className="sub">al {formatPercent(suggestion.annual_rate, 2)}</span></td>
            <td className="num">
              <input className="figure interest-input" type="number" step="0.01" aria-label={`Lordo del periodo al ${formatDate(suggestion.period_end)}`}
                value={amounts[suggestion.period_end] ?? ""}
                onChange={(event) => setAmounts((current) => ({ ...current, [suggestion.period_end]: event.target.value }))} />
            </td>
            <td className="num">{formatCurrency(tax, suggestion.currency)}<span className="sub">{formatPercent(suggestion.tax_rate, 0)}</span></td>
            <td className="num"><strong>{formatCurrency(round(gross - tax), suggestion.currency)}</strong></td>
            <td className="row-actions-cell">
              <button type="button" className="button button-primary button-small" disabled={blocked} onClick={() => void approve(suggestion)}>Registra</button>
              <button type="button" className="button button-quiet button-small" disabled={blocked} onClick={() => void ignore(suggestion)}>Ignora</button>
            </td>
          </tr>;
        })}
      </tbody>
    </table></div>
  </Card>;
}
