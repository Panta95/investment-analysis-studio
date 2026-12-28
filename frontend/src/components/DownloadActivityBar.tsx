import { useEffect, useRef, useState } from "react";

import { DOWNLOAD_STARTED, getDownloadActivity } from "../api/activity";
import { MARKET_DATA_REFRESHED, QUOTES_UPDATED } from "../hooks/useRefresh";
import { downloadLine } from "../lib/downloadActivity";
import type { DownloadActivity } from "../types/downloadActivity";

/** Senza niente in corso basta un'occhiata ogni tanto: così compaiono anche i download delle automazioni. */
const IDLE_MS = 15_000;
/** Mentre si scarica il testo segue il lavoro da vicino. */
const BUSY_MS = 2_000;
/** Se la pagina ha appena ricaricato i dati da sé, a fine download non lo si ripete. */
const RELOADED_RECENTLY_MS = 5_000;

/**
 * La fascia "Scarico …" sotto la testata: dice quando il sistema sta scaricando
 * prezzi, quotazioni, composizioni o cambi, per qualunque pagina o per le
 * automazioni, così chi legge un prezzo sa se è quello aggiornato. Quando il
 * lavoro finisce sparisce, e le pagine aperte rileggono i dati nuovi.
 */
export default function DownloadActivityBar() {
  const [activity, setActivity] = useState<DownloadActivity | null>(null);
  const lastReload = useRef(0);

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    let wasBusy = false;
    let controller: AbortController | null = null;

    async function poll() {
      window.clearTimeout(timer);
      if (stopped || document.visibilityState !== "visible") return;
      controller?.abort();
      const current = new AbortController();
      controller = current;
      let busy = wasBusy;
      try {
        const next = await getDownloadActivity(current.signal);
        if (stopped || current.signal.aborted) return;
        busy = next.busy || next.running.length > 0;
        setActivity(next);
        if (wasBusy && !busy && Date.now() - lastReload.current > RELOADED_RECENTLY_MS) {
          // Prima QUOTES_UPDATED: chi ricarica le pagine; poi i pallini dell'età.
          window.dispatchEvent(new Event(QUOTES_UPDATED));
          window.dispatchEvent(new Event(MARKET_DATA_REFRESHED));
        }
        wasBusy = busy;
      } catch {
        if (current.signal.aborted || stopped) return;
        /* il giro successivo riprova */
      }
      timer = window.setTimeout(() => void poll(), busy ? BUSY_MS : IDLE_MS);
    }

    // Una pagina che ha appena ricaricato i suoi dati (fine di un refresh
    // manuale) lo annuncia: la fascia non lo ripete a ruota.
    const onReloaded = () => { lastReload.current = Date.now(); };
    // Chi avvia un download lo annuncia; il server lo registra appena la
    // richiesta arriva, quindi si guarda subito e di nuovo poco dopo.
    const onStarted = () => {
      void poll();
      window.setTimeout(() => void poll(), 400);
    };
    const onVisible = () => void poll();

    void poll();
    window.addEventListener(MARKET_DATA_REFRESHED, onReloaded);
    window.addEventListener(DOWNLOAD_STARTED, onStarted);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      controller?.abort();
      window.removeEventListener(MARKET_DATA_REFRESHED, onReloaded);
      window.removeEventListener(DOWNLOAD_STARTED, onStarted);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  const line = downloadLine(activity);
  if (!line) return null;
  return <div className="download-bar full-bleed" role="status" aria-live="polite">
    <span className="download-bar-text">
      <b>{line.title}</b>
      {line.names ? <span className="download-bar-names"> · {line.names}</span> : null}
    </span>
    {line.progress ? <span className="download-bar-progress figure">{line.progress}</span> : null}
    {line.share != null ? <span className="download-bar-meter" aria-hidden="true">
      <span style={{ width: `${Math.round(line.share * 100)}%` }} />
    </span> : null}
  </div>;
}
