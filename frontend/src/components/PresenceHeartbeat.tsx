import { useEffect } from "react";

import { sendPresence } from "../api/prices";
import { MARKET_DATA_REFRESHED, QUOTES_UPDATED } from "../hooks/useRefresh";
import { APP_UPDATED } from "./UpdateBanner";

/** Un battito al minuto: il server ne aspetta tre prima di dare l'utente per uscito. */
const BEAT_MS = 60_000;

/**
 * Dice al server che qualcuno sta guardando l'app. Al primo battito il server
 * legge i prezzi correnti, poi li rilegge a ogni intervallo finché la pagina
 * resta visibile: una scheda dimenticata in background non costa chiamate.
 * Quando arrivano quotazioni nuove le pagine aperte si ricaricano da sole;
 * se il server è stato aggiornato, la fascia propone di ricaricare l'app.
 */
export default function PresenceHeartbeat() {
  useEffect(() => {
    let stopped = false;
    let seen: string | null | undefined;
    let announced: string | null = null;
    async function beat() {
      if (document.visibilityState !== "visible") return;
      try {
        const { quotes_version, app_version } = await sendPresence();
        if (stopped) return;
        if (app_version && app_version !== __APP_VERSION__ && app_version !== announced) {
          announced = app_version;
          window.dispatchEvent(new CustomEvent(APP_UPDATED, { detail: app_version }));
        }
        if (seen !== undefined && quotes_version !== seen) {
          window.dispatchEvent(new Event(QUOTES_UPDATED));
          window.dispatchEvent(new Event(MARKET_DATA_REFRESHED));
        }
        seen = quotes_version;
      } catch { /* il battito successivo riprova */ }
    }
    void beat();
    const timer = window.setInterval(() => void beat(), BEAT_MS);
    const onVisible = () => void beat();
    document.addEventListener("visibilitychange", onVisible);
    return () => { stopped = true; window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, []);
  return null;
}
