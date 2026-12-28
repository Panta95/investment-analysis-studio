import type { PriceValidationDetails } from "../types/priceValidation";
/** Il client dell'aggiornamento: legge un flusso, non una risposta.
 *
 * `POST /api/refresh` risponde in NDJSON — un oggetto JSON per riga — perché un
 * portafoglio da dodici ETF può richiedere minuti, e un'attesa muta di quella
 * durata è indistinguibile da una app bloccata. Qui il flusso si legge man mano
 * e si consegna riga per riga a chi disegna.
 *
 * Sta in un file suo perché `request()` fa `response.json()`
 * sull'intero corpo: aspettare tutto il corpo è esattamente ciò che questo
 * endpoint esiste per evitare.
 */

import { readNdjson } from "../lib/ndjson";
import { announceDownload } from "./activity";
import { ApiError, requestResponse, reportDiagnosticError } from "./http";

/** Cosa si può chiedere di aggiornare. Separati perché costano cose diverse e
 *  perché non tutte le pagine li vogliono tutti: in analisi il prezzo di adesso
 *  non c'entra — si disegnano chiusure — mentre i cambi sì, perché una serie in
 *  dollari misurata in euro si ferma dove si ferma il tasso.
 *
 *  "holdings" è il sottostante dei fondi e viaggia da solo, con un pulsante suo:
 *  cambia una volta al mese, mentre i prezzi cambiano ogni giorno. */
export type RefreshTarget = "history" | "quotes" | "fx" | "holdings";

/** *Quali* schede aggiornare, detto nel modo in cui la pagina lo sa. I campi si
 *  combinano: l'analisi manda `portfolio_ids` e `symbols` insieme. */
export interface RefreshScope {
  portfolio_ids?: string[];
  group_ids?: string[];
  card_ids?: string[];
  /** Strumenti senza scheda dietro, come se ne scrivono a mano nell'analisi.
   *  `item_range` è il listing Morningstar scelto: senza, si scarica il primo,
   *  che per un ISIN quotato su otto borse è quasi sempre l'altro. */
  symbols?: { provider: string; symbol: string; item_range?: number | null }[];
  /** Tutti i portafogli dell'utente. */
  wealth?: boolean;
}

export interface RefreshItem extends PriceValidationDetails {
  error_count?: number;
  request_id?: string | null;
  operation_id?: string | null;
  kind: "card" | "symbol" | "fx";
  key: string;
  label: string;
  /** Com'è andata la SERIE STORICA, e solo quella. "skipped" = non gli si è
   *  chiesto niente, era già all'ultima seduta; "unchanged" = si è chiesto e
   *  non c'era niente di nuovo. Il prezzo di adesso ha i campi suoi: sommarli
   *  dava righe che si contraddicevano da sole. */
  status: "updated" | "unchanged" | "skipped" | "error";
  rows_received: number;
  new_rows: number;
  last_date?: string | null;
  /** La serie è ferma da tanto: forse il titolo non quota più. */
  dormant: boolean;
  /** "unavailable" non è un guasto: un'obbligazione un prezzo infragiornaliero
   *  non ce l'ha. "off" vuol dire che non è stato nemmeno chiesto. */
  quote_status: "updated" | "unavailable" | "error" | "off";
  quote_price?: number | null;
  quote_validation?: PriceValidationDetails | null;
  message?: string | null;
}

export interface RefreshSummary {
  total: number;
  updated: number;
  unchanged: number;
  skipped: number;
  errors: number;
}

type RefreshEvent =
  /** I nomi arrivano già qui, e non solo negli `item`: un `item` esce quando la
   *  sua voce è *finita*, quindi con quelli soli si potrebbe nominare al massimo
   *  la riga precedente — e per la prima non ci sarebbe niente da dire. */
  | { event: "start"; total: number; labels: string[] }
  | ({ event: "item"; index: number } & RefreshItem)
  | { event: "done"; results: RefreshItem[]; summary: RefreshSummary };

export interface RefreshRequest {
  scope: RefreshScope;
  targets?: RefreshTarget[];
  /** Scarica anche ciò che risulta già all'ultima seduta chiusa. */
  force?: boolean;
}

/** Avvia un aggiornamento e chiama `onEvent` per ogni riga, appena arriva.
 *
 * Restituisce l'evento finale, così chi non vuole seguire il flusso può
 * limitarsi ad attendere la promise e leggere il riepilogo.
 */
export async function streamRefresh(
  payload: RefreshRequest,
  onEvent: (event: RefreshEvent) => void,
  signal?: AbortSignal
): Promise<{ results: RefreshItem[]; summary: RefreshSummary }> {
  const { response, assertCurrent } = await requestResponse("/api/refresh", {
    method: "POST",
    body: JSON.stringify(payload),
    signal
  });
  // Il flusso è partito: la fascia "Scarico …" lo mostra subito.
  announceDownload();

  const reference = response.headers.get("X-Request-ID");
  if (!response.body) {
    reportDiagnosticError(reference);
    throw new ApiError("Risposta di aggiornamento vuota.", response.status, undefined, reference);
  }

  let last: { results: RefreshItem[]; summary: RefreshSummary } | null = null;
  try {
    for await (const event of readNdjson<RefreshEvent>(response.body, signal)) {
      assertCurrent();
      if (event.event === "item" && (
        event.status === "error" || event.quote_status === "error" || (event.error_count ?? 0) > 0
      )) {
        reportDiagnosticError(event.operation_id ?? reference);
      }
      onEvent(event);
      if (event.event === "done") {
        last = { results: event.results, summary: event.summary };
      }
    }
  } catch (error) {
    if (signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) throw error;
    reportDiagnosticError(reference);
    throw new ApiError(
      error instanceof Error ? error.message : "Aggiornamento interrotto.",
      0, undefined, reference
    );
  }
  assertCurrent();
  if (!last) {
    // Il flusso si è interrotto prima della riga finale: succede se la
    // connessione cade a metà. Dirlo è meglio che restituire un riepilogo
    // inventato su righe parziali.
    reportDiagnosticError(reference);
    throw new ApiError("Aggiornamento interrotto prima della fine.", 0, undefined, reference);
  }
  return last;
}
