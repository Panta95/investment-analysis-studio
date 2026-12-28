import type { PillTone } from "../../components/ui/Pill";
import type { DiagnosticEvent, DiagnosticIssue } from "../../api/diagnostics";

export type DiagnosticsTab = "problemi" | "eventi" | "test" | "sistema";

export const DIAGNOSTICS_TABS: { value: DiagnosticsTab; label: string }[] = [
  { value: "problemi", label: "Problemi" },
  { value: "eventi", label: "Registro eventi" },
  { value: "test", label: "Test dei provider" },
  { value: "sistema", label: "Sistema" }
];

/** La scheda dall'indirizzo; un riferimento senza scheda porta al registro, come prima. */
export function parseDiagnosticsTab(value: string | null, reference: string | null): DiagnosticsTab {
  if (DIAGNOSTICS_TABS.some((tab) => tab.value === value)) return value as DiagnosticsTab;
  return reference ? "eventi" : "problemi";
}

/** I filtri condivisi da Problemi e Registro eventi. */
export interface DiagnosticsFilters {
  period: string;
  level: string;
  category: string;
  provider: string;
  reference: string;
  /** Il problema di cui si guardano gli eventi, con il titolo per la pillola. */
  group: { id: string; title: string } | null;
}

export const EMPTY_FILTERS: DiagnosticsFilters = { period: "24", level: "", category: "", provider: "", reference: "", group: null };

export const PERIODS = [
  { value: "1", label: "1 ora" },
  { value: "24", label: "24 ore" },
  { value: "168", label: "7 giorni" },
  { value: "all", label: "Tutto" }
];

export const LEVELS = [
  { value: "ERROR", label: "Errori" },
  { value: "WARNING", label: "Avvisi" },
  { value: "INFO", label: "Informazioni" },
  { value: "DEBUG", label: "Debug" }
];

export const CATEGORIES: Record<string, string> = {
  imports: "Importazioni", browser: "Browser", backend: "Backend", providers: "Provider", data: "Qualità dei dati"
};

export const PROVIDERS: Record<string, string> = {
  morningstar: "Morningstar", yahoo: "Yahoo", borsaitaliana: "Borsa Italiana", simpletools: "SimpleTools",
  coingecko: "CoinGecko", esplora: "Esplora (Bitcoin)", evm_rpc: "Nodi EVM", evm_indexer: "Indicizzatori EVM",
  solana_rpc: "Nodo Solana", cosmos_lcd: "Nodi Cosmos", cosmos_registry: "Chain-registry Cosmos"
};

const ACTIVITIES: Record<string, string> = {
  history: "storico", quotes: "prezzo corrente", holdings: "holdings", fx: "cambi", backup: "backup"
};

export function filtersQuery(filters: DiagnosticsFilters, now = Date.now()): URLSearchParams {
  const query = new URLSearchParams();
  if (filters.period !== "all") query.set("since", new Date(now - Number(filters.period) * 3600000).toISOString());
  if (filters.level) query.set("level", filters.level);
  if (filters.provider) query.set("provider", filters.provider);
  if (filters.category) query.set("category", filters.category);
  if (filters.reference.trim()) query.set("reference", filters.reference.trim());
  if (filters.group) query.set("group", filters.group.id);
  return query;
}

/** Da dove viene un problema: provider o categoria, poi l'attività e l'oggetto. */
export function issueSource(issue: DiagnosticIssue): string {
  const parts = [issue.provider ? PROVIDERS[issue.provider] ?? issue.provider : CATEGORIES[issue.category] ?? issue.category];
  if (issue.activity) parts.push(ACTIVITIES[issue.activity] ?? issue.activity);
  // L'identificativo di una scheda non dice nulla: c'è il pulsante "Scheda".
  if (issue.entity_id && issue.entity_type !== "card") parts.push(issue.entity_id);
  return parts.join(" · ");
}

export const levelClass = (level: string) =>
  level === "ERROR" ? "err" : level === "WARNING" ? "wrn" : level === "DEBUG" ? "dbg" : "inf";

export const EVENT_NAMES: Record<string, string> = {
  "import.cleared": "Importazioni svuotate, transazioni conservate",
  "import.pdf_page": "Lettura pagina PDF", "import.pdf_failed": "Apertura PDF fallita",
  "import.review": "Righe da verificare nell’importazione",
  "import.parsed": "Documento analizzato", "import.already_loaded": "Documento già caricato",
  "import.merged": "Fonti unite", "import.matched": "Operazione esistente riconosciuta",
  "import.conflict": "Fonti discordanti", "import.resolved": "Confronto risolto",
  "client.render": "Errore di visualizzazione", "client.exception": "Errore del browser",
  "client.rejection": "Operazione browser non gestita", "client.network": "Collegamento al server fallito",
  "client.response": "Risposta del server illeggibile", "client.handled": "Errore segnalato nell’interfaccia",
  "client.warning": "Avvisi applicativi storici",
  "application.warning": "Avviso applicativo",
  "automation.item_completed": "Esito acquisizione automatica",
  "automation.item_failed": "Acquisizione automatica fallita",
  "runtime.step_started": "Passaggio del test avviato", "runtime.step_completed": "Passaggio del test concluso",
  "runtime.completed": "Test dei provider concluso", "runtime.step_failed": "Passaggio del test fallito",
  "runtime.failed": "Esecuzione del test fallita", "runtime.cleanup_failed": "Pulizia del test non riuscita",
  "app.started": "Backend avviato", "debug.start": "Debug attivato", "debug.extend": "Debug esteso",
  "debug.stop": "Debug disattivato", "debug.expired": "Debug scaduto", "operation.started": "Operazione avviata",
  "operation.completed": "Operazione completata", "operation.failed": "Operazione fallita",
  "request.failed": "Errore del backend", "request.completed": "Richiesta completata",
  "request.interrupted": "Risposta interrotta", "request.cancelled": "Richiesta annullata",
  "service.failed": "Errore del servizio", "refresh.item": "Esito aggiornamento strumento",
  "refresh.completed": "Riepilogo aggiornamento", "provider.result": "Dati ricevuti",
  "provider.failed": "Errore del provider", "app.start_failed": "Avvio del backend fallito",
  "provider.http": "Risposta Morningstar", "provider.retry": "Nuovo tentativo Morningstar",
  "provider.lock_acquired": "Accesso al provider ottenuto", "session.ready": "Sessione pronta",
  "session.browser_started": "Avvio sessione browser", "session.waf": "Verifica di accesso Morningstar",
  "refresh.history_failed": "Storico non aggiornato", "refresh.quote_failed": "Quotazione non aggiornata",
  "refresh.holdings_failed": "Composizione non aggiornata", "provider.import_failed": "Caricamento mstarpy fallito",
  "provider.optional_failed": "Dato facoltativo non disponibile", "provider.normalized": "Dati normalizzati",
  "automation.backup_failed": "Backup automatico non riuscito"
};

/** La riga di contesto di un evento: provider, operazione, oggetto, codice. */
export function eventContext(event: DiagnosticEvent): string {
  const text = (value: unknown) => typeof value === "string" || typeof value === "number" ? String(value) : null;
  return [
    event.provider, event.operation, text(event.activity), text(event.symbol) ?? text(event.identifier),
    event.error_code, event.method && event.route ? `${text(event.method)} ${text(event.route)}` : null
  ].filter(Boolean).join(" · ");
}

/** Il riferimento con cui ritrovare gli eventi correlati: operazione, se no richiesta. */
export const eventReference = (event: DiagnosticEvent) => event.operation_id ?? event.request_id ?? null;

const sameDay = (a: Date, b: Date) =>
  a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

/** "17:00:06" oggi, "03/11 17:00:06" negli altri giorni. */
export function eventTime(value: string, now = new Date()): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const time = date.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  if (sameDay(date, now)) return time;
  return `${date.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit" })} ${time}`;
}

/** "3 giorni, 8 ore", "2 ore, 5 minuti", "12 minuti". */
export function formatUptime(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  const unit = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  if (days) return `${unit(days, "giorno", "giorni")}, ${unit(hours % 24, "ora", "ore")}`;
  if (hours) return `${unit(hours, "ora", "ore")}, ${unit(minutes % 60, "minuto", "minuti")}`;
  return unit(minutes, "minuto", "minuti");
}

export const SESSION_STATES: Record<string, [string, PillTone]> = {
  ok: ["presente", "measured"], missing: ["assente", "neutral"], expired: ["scaduta", "estimate"],
  invalid: ["non valida", "loss"], incomplete: ["incompleta", "estimate"]
};

/** L'ora d'inizio dello spazio `slot` (0 = 23 ore fa, 23 = l'ora in corso). */
export function slotHour(slot: number, now = new Date()): string {
  const date = new Date(now.getTime() - (23 - slot) * 3600000);
  return `${String(date.getHours()).padStart(2, "0")}:00`;
}
