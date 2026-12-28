import { ScrollBox } from "./CollapsiblePanel";
import { useEffect, useId, useState } from "react";
import { PriceValidationDetails } from "./PriceValidationDetails";
import { RefreshItem } from "../api/refresh";
import { RefreshState } from "../hooks/useRefresh";
import { inFlightLabel } from "../lib/refreshProgress";
import { formatDate, formatNumber } from "../lib/format";

interface Props {
  state: RefreshState;
  /** Riscarica anche ciò che è stato saltato. Se manca, il pulsante non compare. */
  onForce?: () => void;
  forceDisabled?: boolean;
  /** Cosa si sta aggiornando. Cambia le colonne, non la struttura: le stesse
   *  righe descrivono due lavori diversi, e chiamare "ultima chiusura" la data
   *  di una composizione sarebbe una didascalia sbagliata. */
  variant?: "prices" | "history" | "quotes" | "holdings";
}

const STATUS_LABEL: Record<RefreshItem["status"], string> = {
  updated: "aggiornato",
  unchanged: "nessuna novità",
  // "non richiesto" e non "già aggiornato": si salta anche quando la serie è
  // indietro ma la si è appena chiesta, e lì "già aggiornato" contraddirebbe il
  // dettaglio che sta due colonne più in là. Il perché lo dice quello.
  skipped: "non richiesto",
  error: "errore"
};

/** L'avanzamento mentre lavora, la tabella di esito quando ha finito.
 *
 * Prima ogni pagina appiattiva l'esito in una frase — «8 posizioni aggiornate,
 * errori: …» — e il backend mandava già, per ogni riga, tutto quello che
 * servirebbe a una tabella. Qui quella tabella c'è, ed è una sola.
 */
export function RefreshPanel({ state, onForce, forceDisabled = false, variant = "prices" }: Props) {
  const { running, total, results, summary, error } = state;
  const inFlight = inFlightLabel(state);
  const [expanded, setExpanded] = useState(true);
  const detailsId = useId();

  // Un nuovo aggiornamento riapre i dettagli; i singoli risultati in arrivo
  // rispettano invece la scelta di chi li ha richiusi mentre il lavoro prosegue.
  useEffect(() => {
    if (running) setExpanded(true);
  }, [running]);

  if (!running && !results.length && !error) return null;

  const done = results.length;
  const skipped = summary?.skipped ?? results.filter((r) => r.status === "skipped").length;
  const holdings = variant === "holdings";
  const quotes = variant === "quotes";
  const showHistory = !quotes;
  const showQuotes = quotes || variant === "prices";
  const title = holdings ? "Aggiornamento sottostanti"
    : variant === "history" ? "Aggiornamento prezzi storici"
    : quotes ? "Aggiornamento prezzi attuali" : "Aggiornamento prezzi";

  return (
    // In una tessera come ogni altra tabella della app: a tutta larghezza sul
    // fondo della pagina sembrava un pezzo di un'altra applicazione. Il fondo
    // chiaro serve anche al pulsante di ripiego, che sul grigio della pagina
    // era indistinguibile dal testo.
    <div className="refresh-panel panel-surface">
      <div className="panel-header">
        <strong>{title}</strong>
        <button
          className="secondary-button compact-action"
          type="button"
          aria-expanded={expanded}
          aria-controls={detailsId}
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? "Nascondi dettagli" : "Mostra dettagli"}
        </button>
      </div>
      {running ? (
        <div className="status-banner busy-banner" role="status">
          {/* Conteggio e nome arrivano dal backend prima di iniziare: senza, il
              banner direbbe "sto lavorando" senza dire quanto manca né su cosa. */}
          {total ? `${Math.min(done + 1, total)} di ${total}` : "Aggiornamento in corso"}
          {inFlight ? ` — ${inFlight}` : ""}
        </div>
      ) : null}

      {error ? <div className="error-banner">{error}</div> : null}

      <div id={detailsId} hidden={!expanded}>
        {results.length ? (
          <ScrollBox scrollId="refresh-panel-1" className="table-scroll" label="Elenco dati">
            <table className="metrics-table compact-table stacked-table">
              <thead>
                <tr>
                  <th>Voce</th>
                  {/* Serie storica e prezzo di adesso sono due fatti, e stanno in
                      due colonne: in una sola si contraddicevano. */}
                  <th>{holdings ? "Composizione" : quotes ? "Esito" : "Serie storica"}</th>
                  {showHistory && <>
                    <th className="num">{holdings ? "Titoli" : "Righe nuove"}</th>
                    <th>{holdings ? "Composizione al" : "Ultima chiusura"}</th>
                  </>}
                  {showQuotes && <th className="num">{quotes ? "Prezzo attuale" : "Prezzo ora"}</th>}
                  <th>Dettaglio</th>
                </tr>
              </thead>
              <tbody>
                {results.map((item) => (
                  <tr key={`${item.kind}:${item.key}`} className={quotes && quoteStatus(item) === "error" ? "refresh-row-error" : rowClass(item)}>
                    <td data-label="Voce">{item.label}</td>
                    <td data-label={holdings ? "Composizione" : quotes ? "Esito" : "Serie storica"}>
                      {quotes ? quoteStatusLabel(item) : STATUS_LABEL[item.status]}{!holdings && (item.status === "updated" || item.status === "unchanged") && Boolean(item.rows_skipped) ? " con avvisi" : ""}
                    </td>
                    {showHistory && <>
                      <td data-label={holdings ? "Titoli" : "Righe nuove"} className="num">
                        {item.new_rows || "—"}
                      </td>
                      <td data-label={holdings ? "Composizione al" : "Ultima chiusura"}>
                        {item.last_date ? formatDate(item.last_date) : "—"}
                      </td>
                    </>}
                    {showQuotes && (
                      <td data-label={quotes ? "Prezzo attuale" : "Prezzo ora"} className="num">
                        {quoteCell(item)}
                      </td>
                    )}
                    <td data-label="Dettaglio">{item.message ?? ""}<PriceValidationDetails data={item} /><PriceValidationDetails data={item.quote_validation} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollBox>
        ) : null}
      </div>

      {summary && !running ? (
        <div className="refresh-summary">
          <span className="status-note">{quotes ? quoteSummaryText(results, summary.errors) : summaryText(summary)}</span>
          {/* Il ripiego compare solo quando c'è qualcosa da riscaricare: è
              l'unico esito in cui si potrebbe volere l'opposto di quello che
              si è ottenuto. */}
          {skipped && onForce ? (
            <button className="secondary-button compact-action" type="button" onClick={onForce} disabled={forceDisabled}>
              Riscarica comunque
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

// Nell'esito del backend `status` descrive lo storico (o i cambi). Per una
// richiesta di sole quotazioni contano invece i campi `quote_*` delle schede.
function quoteStatus(item: RefreshItem): RefreshItem["status"] | "unavailable" {
  if (item.kind !== "card" || item.status === "error") return item.status;
  return item.quote_status === "off" ? "skipped" : item.quote_status;
}

function quoteStatusLabel(item: RefreshItem): string {
  const status = quoteStatus(item);
  return status === "unavailable" ? "quotazione non disponibile" : STATUS_LABEL[status];
}

function quoteSummaryText(results: RefreshItem[], errors: number): string {
  const counts = { updated: 0, unchanged: 0, skipped: 0, error: 0, unavailable: 0 };
  for (const item of results) counts[quoteStatus(item)]++;
  const summary = summaryText({ ...counts, errors: Math.max(errors, counts.error) });
  return counts.unavailable
    ? `${summary.slice(0, -1)}, ${counts.unavailable} senza quotazione corrente.`
    : summary;
}

/** Il prezzo di adesso, o il motivo per cui non c'è.
 *
 * «non quotato» non è un difetto: di un'obbligazione un prezzo infragiornaliero
 * non esiste, e la posizione vale l'ultima chiusura. Un trattino direbbe
 * "manca", che è un'altra cosa. */
function quoteCell(item: RefreshItem): string {
  if (item.quote_price != null) return formatNumber(item.quote_price, 4);
  if (item.quote_status === "unavailable") return "non quotato";
  if (item.quote_status === "error") return "non letto";
  return "—";
}

function rowClass(item: RefreshItem): string {
  if (item.status === "error") return "refresh-row-error";
  // Una serie ferma da settimane non è un errore, ma non è nemmeno una
  // conferma: nella app quello è ambra.
  if (item.dormant || item.rows_skipped) return "refresh-row-frozen";
  return "";
}

function summaryText(summary: {
  updated: number;
  unchanged: number;
  skipped: number;
  errors: number;
}): string {
  const parts = [`${summary.updated} aggiornati`];
  if (summary.skipped) parts.push(`${summary.skipped} non richiesti`);
  if (summary.unchanged) parts.push(`${summary.unchanged} senza novità`);
  if (summary.errors) parts.push(`${summary.errors} con errori`);
  return `${parts.join(", ")}.`;
}
