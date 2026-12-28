/** I download in corso, come li legge la fascia "Scarico …" (`GET /api/activity`). */
export type DownloadKind = "history" | "quotes" | "holdings" | "fx";

export interface RunningDownload {
  activity: DownloadKind | string;
  card_id: string | null;
  /** Il nome della scheda, o il simbolo / la coppia di valute senza scheda. */
  label: string;
  source: "manual" | "automation";
  started_at: string;
}

export interface DownloadActivity {
  /** Vero anche fra una voce e l'altra di un aggiornamento di più voci. */
  busy: boolean;
  running: RunningDownload[];
  /** Voci previste e finite degli aggiornamenti manuali in corso: il "2 di 5". */
  total: number;
  done: number;
  /** Voci ancora in coda nelle automazioni, dopo quella in corso. */
  pending: number;
}
