import { ApiError, rawRequest } from "../api/http";
import { mutationScope } from "./bridge";
import type { HistoryAction, HistoryChange, HistoryResources, HistoryResponse, HistoryState } from "./types";

type Send = typeof rawRequest;
type Draft = { dirty: boolean; stale: boolean; revision?: number; reload: () => Promise<void> };
type Pending = { path: string; options: RequestInit; identity: string; command: boolean };
interface HistoryView {
  state: HistoryState | null; busy: boolean; error: string; notice: string;
  dirty: boolean; stale: boolean; pending: boolean; toast: HistoryAction | null;
}
const emptyResources = (): HistoryResources => ({ portfolio_ids: [], account_ids: [], card_ids: [] });

/** Una sola unità di invio per utente. Non aggiorna revisioni per ritentare un conflitto. */
export class HistoryStore {
  private view: HistoryView = { state: null, busy: false, error: "", notice: "", dirty: false, stale: false, pending: false, toast: null };
  private listeners = new Set<() => void>();
  private changes = new Set<(event: HistoryChange) => void>();
  private drafts = new Map<string, Draft>();
  private pending: Pending | null = null;
  private active = true;
  private readSequence = 0;
  private broadcast: (() => void) | null = null;
  constructor(
    private send: Send = rawRequest,
    private key: () => string = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join(""),
    readonly userId?: string
  ) {}
  snapshot = () => this.view;
  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  onChange = (fn: (event: HistoryChange) => void) => { this.changes.add(fn); return () => { this.changes.delete(fn); }; };
  start(broadcast: () => void) { this.active = true; this.broadcast = broadcast; }
  stop() { this.active = false; this.readSequence++; this.broadcast = null; }
  private publish(patch: Partial<HistoryView>) {
    if (!this.active) return;
    this.view = { ...this.view, ...patch };
    this.listeners.forEach(fn => fn());
  }
  private draftStatus() {
    this.publish({ dirty: [...this.drafts.values()].some(d => d.dirty), stale: [...this.drafts.values()].some(d => d.stale) });
  }
  draft(id: string, dirty: boolean, reload: () => Promise<void>) {
    const old = this.drafts.get(id);
    this.drafts.set(id, { dirty, reload, revision: dirty && old?.dirty ? old.revision : this.view.state?.revision, stale: dirty && Boolean(old?.stale) });
    if (old?.dirty !== dirty) this.draftStatus();
  }
  removeDraft(id: string) { this.drafts.delete(id); this.draftStatus(); }
  private markDraftsStale() {
    this.drafts.forEach(draft => { if (draft.dirty) draft.stale = true; });
    this.draftStatus();
  }
  async realign() {
    if (this.view.busy || this.pending) return;
    this.publish({ busy: true, error: "" });
    try {
      await this.refresh(true);
      const revision = this.view.state?.revision;
      await Promise.all([...this.drafts.values()].filter(d => d.stale).map(d => d.reload()));
      await this.refresh(true);
      if (revision !== this.view.state?.revision) throw new Error("I dati sono cambiati ancora. Rileggili prima di salvare.");
      this.drafts.forEach(d => { d.stale = false; d.revision = revision; });
      this.draftStatus();
      this.publish({ notice: "Dati riletti. La bozza è conservata: confrontala con i valori salvati prima di inviarla." });
    } catch (error) { this.fail(error); }
    finally { this.publish({ busy: false }); }
  }
  private emit(resources: HistoryResources, external: boolean, all = false) {
    if (!this.active) return;
    if (external) this.markDraftsStale();
    const event = { resources, external, all, revision: this.view.state?.revision ?? 0 };
    this.changes.forEach(fn => fn(event));
  }
  private accept(state: HistoryState, external: boolean) {
    const previous = this.view.state;
    if (previous && state.revision < previous.revision) return;
    this.publish({ state });
    if (external && previous && state.revision !== previous.revision) this.emit(emptyResources(), true, true);
  }
  async refresh(external = true): Promise<HistoryState | null> {
    const ticket = ++this.readSequence;
    try {
      const state = await this.send<HistoryState>("/api/history");
      if (!this.active || ticket !== this.readSequence) return null;
      this.accept(state, external);
      return state;
    } catch (error) { if (this.active && ticket === this.readSequence) this.fail(error); throw error; }
  }
  report(error: unknown) { this.fail(error); }
  private fail(error: unknown) {
    this.publish({ error: error instanceof Error ? error.message : "Richiesta non riuscita." });
  }
  dismiss() { this.publish({ toast: null }); }
  dismissNotice() { this.publish({ error: "", notice: "" }); }
  private checkAvailable() {
    if (!this.active) throw new DOMException("", "AbortError");
    if (this.view.busy) throw new Error("Attendi il completamento della richiesta in corso.");
  }
  async mutate<T>(path: string, options: RequestInit): Promise<T> {
    this.checkAvailable();
    const identity = JSON.stringify([path, options.method, options.body]);
    if (this.pending) {
      if (identity !== this.pending.identity) throw new Error("L'esito dell'ultimo invio non è confermato. Riprova la richiesta precedente prima di modificarla.");
      return this.perform<T>(this.pending);
    }
    // Una seconda bozza non acquisisce implicitamente la revisione di un altro
    // salvataggio locale: il suo stato di partenza resta quello della compilazione.
    if ([...this.drafts.values()].some(d => d.dirty && d.revision !== undefined && d.revision !== this.view.state?.revision)) this.markDraftsStale();
    if (this.view.stale) throw new Error("I dati sono cambiati: rileggili conservando la bozza prima di salvare.");
    this.publish({ busy: true });
    try {
      if (!this.view.state) await this.refresh();
      if (!this.active || !this.view.state) throw new Error("Cronologia non disponibile: riprova il caricamento.");
      const supported = mutationScope(path, options.method) === "supported";
      const headers = { ...Object.fromEntries(new Headers(options.headers).entries()), ...(supported ? {
        "Idempotency-Key": this.key(), "X-History-Revision": String(this.view.state.revision)
      } : {}) };
      return await this.perform<T>({ path, identity, options: { ...options, headers }, command: false });
    } finally { this.publish({ busy: false }); }
  }
  async command(direction: "undo" | "redo" | "clear", actionId?: string) {
    this.checkAvailable();
    if (this.pending) throw new Error("Conferma prima l'esito della richiesta precedente.");
    if (direction !== "clear" && this.view.dirty) throw new Error("Salva o annulla la compilazione prima di usare la cronologia.");
    const state = this.view.state;
    if (!state) throw new Error("Cronologia non disponibile.");
    const action = direction === "undo" ? state.undo_action : state.redo_action;
    // Il toast conserva la propria azione: mai ripiegare sull'ultima corrente.
    if (direction !== "clear" && (!action || (actionId && action.id !== actionId))) throw new Error("Questa azione non è più l'ultima disponibile. Consulta la cronologia.");
    const body = { expected_revision: state.revision, ...(direction === "clear" ? {} : { action_id: actionId ?? action!.id }) };
    const path = `/api/history/${direction}`;
    return this.perform<HistoryResponse>({ path, identity: JSON.stringify([path, "POST", JSON.stringify(body)]), options: { method: "POST", body: JSON.stringify(body), headers: { "Idempotency-Key": this.key() } }, command: true });
  }
  async retry() {
    this.checkAvailable();
    if (this.pending) {
      const result = await this.perform(this.pending, true);
      return result;
    }
  }
  private async perform<T>(packet: Pending, retriedFromBanner = false): Promise<T> {
    this.publish({ busy: true, error: "", notice: "" });
    const previous = this.view.state;
    const wasPending = Boolean(this.pending);
    const expected = packet.command ? JSON.parse(String(packet.options.body)).expected_revision : Number(new Headers(packet.options.headers).get("X-History-Revision") ?? previous?.revision);
    this.readSequence++;
    let completed = false;
    let savedResponse: T;
    try {
      const response = await this.send<T>(packet.path, packet.options);
      if (!this.active) throw new DOMException("", "AbortError");
      completed = true;
      savedResponse = response;
      this.pending = null;
      this.publish({ pending: false });
      // Una ricevuta può precedere altre scritture: il GET rimane necessario.
      if (packet.command) this.accept((response as HistoryResponse).state, false);
      const state = await this.refresh(false);
      const changed = !state || state.revision !== previous?.revision;
      if (changed || retriedFromBanner || wasPending) {
        const resources = packet.command ? (response as HistoryResponse).resources : state?.undo_action?.resources ?? emptyResources();
        this.emit(resources, retriedFromBanner || Boolean(state && state.revision > expected + 1), true);
        this.broadcast?.();
      }
      if (!packet.command && !wasPending && mutationScope(packet.path, packet.options.method) === "supported" && packet.options.method === "DELETE" && state?.undo_action && state.revision === (previous?.revision ?? -1) + 1 && state.undo_action.id !== previous?.undo_action?.id && state.undo_action.operation === "delete") this.publish({ toast: state.undo_action });
      if (packet.command) this.publish({ toast: null, notice: packet.path.endsWith("clear") ? "Cronologia svuotata. I dati correnti sono invariati." : packet.path.endsWith("undo") ? "Modifica annullata." : "Modifica ripetuta." });
      return response;
    } catch (error) {
      if (!this.active) throw error;
      if (!completed && (!(error instanceof ApiError) || error.status >= 500)) {
        // Solo i percorsi idempotenti possono essere ritrasmessi in sicurezza.
        if (packet.command || mutationScope(packet.path, packet.options.method) === "supported") {
          this.pending = packet;
          this.publish({ pending: true });
        }
      } else this.pending = null;
      if (error instanceof ApiError && error.status === 409) this.markDraftsStale();
      this.fail(error);
      try { await this.refresh(true); } catch { /* il messaggio resta visibile */ }
      if (completed) {
        this.emit(emptyResources(), retriedFromBanner, true);
        this.broadcast?.();
        // Dati salvati: un GET fallito non deve indurre un secondo inserimento.
        return savedResponse!;
      }
      throw error;
    } finally { this.publish({ busy: false, pending: Boolean(this.pending) }); }
  }
}
