import { useCallback, useEffect, useRef, useState } from "react";

import {
  RefreshItem,
  RefreshRequest,
  RefreshScope,
  RefreshSummary,
  RefreshTarget,
  streamRefresh
} from "../api/refresh";
import { errorMessage } from "../lib/format";

export interface RefreshState {
  running: boolean;
  /** Quante voci ci sono in tutto, dichiarate all'inizio: serve al "5 di 12". */
  total: number;
  /** I nomi di tutte le voci, nell'ordine in cui verranno lavorate. Arrivano
   *  con la prima riga del flusso, prima che il lavoro cominci. */
  labels: string[];
  /** Le righe finite finora, in ordine di arrivo. */
  results: RefreshItem[];
  /** L'ultima riga finita. Serve alla tabella, non al banner: quella in
   *  lavorazione è la successiva (vedi `lib/refreshProgress`). */
  current: RefreshItem | null;
  summary: RefreshSummary | null;
  error: string;
}

/** Emesso a fine aggiornamento: i prezzi non passano dalla cronologia, e chi
 *  ne mostra l'età (il pallino in testata) deve poterlo sapere. */
export const MARKET_DATA_REFRESHED = "market-data-refreshed";

/** Emesso quando l'aggiornamento automatico porta quotazioni nuove mentre la
 *  pagina è aperta: le viste con i valori correnti si ricaricano. */
export const QUOTES_UPDATED = "quotes-updated";

const IDLE: RefreshState = {
  running: false,
  total: 0,
  labels: [],
  results: [],
  current: null,
  summary: null,
  error: ""
};

/** Lo stato di un aggiornamento in corso, condiviso da tutte le pagine.
 *
 * Ogni pagina teneva il proprio: un booleano di caricamento e una stringa
 * riassuntiva composta a mano, diversa in ciascuna. Qui lo stato è uno, e le
 * pagine cambiano solo per lo scope che chiedono.
 */
export function useRefresh() {
  const [state, setState] = useState<RefreshState>(IDLE);
  // Una corsa alla volta: premere due volte non deve far arrivare due flussi
  // sullo stesso stato, che si sovrascriverebbero a vicenda.
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => {
    active.current?.abort();
    active.current = null;
  }, []);

  const run = useCallback(
    async (
      scope: RefreshScope,
      options: { targets?: RefreshTarget[]; force?: boolean } = {}
    ): Promise<RefreshSummary | null> => {
      if (active.current) return null;
      const controller = new AbortController();
      active.current = controller;
      setState({ ...IDLE, running: true });

      const payload: RefreshRequest = { scope, ...options };
      try {
        const outcome = await streamRefresh(payload, (event) => {
          if (event.event === "start") {
            setState((previous) => ({
              ...previous,
              total: event.total,
              labels: event.labels ?? []
            }));
            return;
          }
          if (event.event === "item") {
            const { event: _event, index: _index, ...item } = event;
            setState((previous) => ({
              ...previous,
              current: item,
              results: [...previous.results, item]
            }));
            return;
          }
          setState((previous) => ({
            ...previous,
            results: event.results,
            summary: event.summary,
            current: null
          }));
        }, controller.signal);
        if (controller.signal.aborted) return null;
        setState((previous) => ({ ...previous, running: false }));
        window.dispatchEvent(new Event(MARKET_DATA_REFRESHED));
        return outcome.summary;
      } catch (caught) {
        if (controller.signal.aborted) return null;
        setState((previous) => ({
          ...previous,
          running: false,
          current: null,
          error: errorMessage(caught)
        }));
        return null;
      } finally {
        if (active.current === controller) active.current = null;
      }
    },
    []
  );

  const reset = useCallback(() => setState(IDLE), []);

  return { ...state, run, reset };
}
