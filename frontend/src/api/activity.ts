import type { DownloadActivity } from "../types/downloadActivity";
import { request } from "./http";

/** Emesso quando questa pagina avvia un download: la fascia lo mostra subito,
 *  senza aspettare il suo giro di lettura. */
export const DOWNLOAD_STARTED = "download-started";

export async function getDownloadActivity(signal?: AbortSignal): Promise<DownloadActivity> {
  return request("/api/activity", { signal });
}

/** Lo chiamano le funzioni API che avviano un download (prezzi, composizioni,
 *  cambi): così nessun chiamante deve ricordarsene. */
export function announceDownload() {
  window.dispatchEvent(new Event(DOWNLOAD_STARTED));
}
