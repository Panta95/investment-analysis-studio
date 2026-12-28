import { createContext, useContext, useEffect, useLayoutEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { installMutationBridge } from "./bridge";
import { HistoryStore } from "./store";
import type { HistoryChange } from "./types";
import { HistoryPanel, HistoryFeedback } from "./HistoryControls";
import { historyShortcut } from "./shortcuts";

const Context = createContext<{ store: HistoryStore; open: () => void } | null>(null);
export function HistoryProvider({ userId, children }: { userId: string; children: ReactNode }) {
  const [store] = useState(() => new HistoryStore(undefined, undefined, userId));
  const [open, setOpen] = useState(false);
  const location = useLocation();
  useLayoutEffect(() => {
    let channel: BroadcastChannel | null = null;
    try { channel = new BroadcastChannel(`investment-history:${userId}`); } catch { /* polling resta attivo */ }
    store.start(() => { try { channel?.postMessage("changed"); } catch { /* polling */ } });
    const uninstall = installMutationBridge(store);
    const refresh = () => { if (document.visibilityState === "visible" && !store.snapshot().busy) void store.refresh().catch(() => undefined); };
    if (channel) channel.onmessage = refresh;
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    const interval = window.setInterval(refresh, 15000);
    return () => {
      uninstall(); store.stop(); channel?.close(); clearInterval(interval);
      window.removeEventListener("focus", refresh); document.removeEventListener("visibilitychange", refresh);
    };
  }, [store, userId]);
  useEffect(() => { if (!store.snapshot().busy) void store.refresh().catch(() => undefined); }, [store, location.pathname]);
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      const command = historyShortcut(event, Boolean(document.querySelector("dialog[open], [aria-modal='true']")));
      if (!command) return;
      const view = store.snapshot();
      if (view.busy || view.dirty || view.pending || !view.state?.[`can_${command}`]) return;
      event.preventDefault();
      void store.command(command).catch(error => store.report(error));
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [store]);
  return <Context.Provider value={{ store, open: () => setOpen(true) }}>
    {children}
    <HistoryFeedback />
    {open && <HistoryPanel onClose={() => setOpen(false)} />}
  </Context.Provider>;
}
export function useHistory() {
  const context = useContext(Context);
  if (!context) throw new Error("HistoryProvider mancante");
  const view = useSyncExternalStore(context.store.subscribe, context.store.snapshot);
  return { ...context, ...view };
}
/** La funzione aggiornata legge la bozza corrente, senza risottoscrizioni per battitura. */
export function useHistoryRefresh(callback: (event: HistoryChange) => void) {
  const { store } = useHistory();
  const latest = useRef(callback); latest.current = callback;
  useEffect(() => store.onChange(event => latest.current(event)), [store]);
}
export function useHistoryVersion() {
  const [version, setVersion] = useState(0);
  useHistoryRefresh(() => setVersion(value => value + 1));
  return version;
}
export function useHistoryDraft(id: string, dirty: boolean, reload: () => Promise<void>) {
  const { store } = useHistory();
  const instance = useId();
  const key = `${id}:${instance}`;
  const latest = useRef(reload); latest.current = reload;
  useLayoutEffect(() => { store.draft(key, dirty, () => latest.current()); }, [store, key, dirty]);
  useEffect(() => () => store.removeDraft(key), [store, key]);
}

export function HistoryWorkspace({ children }: { children: ReactNode }) {
  const { busy, state } = useHistory();
  if (!state) return <main className="workspace-page" aria-busy="true"><p>Caricamento della cronologia e dei dati personali…</p></main>;
  return <div className="history-workspace" inert={busy}>{children}</div>;
}
