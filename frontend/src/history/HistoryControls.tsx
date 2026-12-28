import { useEffect } from "react";
import { Link } from "react-router-dom";
import { useConfirm } from "../components/ConfirmDialog";
import Icon from "../components/ui/Icon";
import { Pill } from "../components/ui/Pill";
import SidePanel from "../components/ui/SidePanel";
import { formatDateTime, formatTime } from "../lib/format";
import { useHistory } from "./HistoryProvider";
import type { HistoryAction } from "./types";

/** Annulla e Ripeti: icone nella testata, con la descrizione nel pannello della
 *  Cronologia. Il nome accessibile dice sempre cosa farebbero ("Annulla: …"). */
export function HistoryButtons({ described = false }: { described?: boolean }) {
  const { store, state, busy, dirty, pending } = useHistory();
  return <div className={described ? "history-buttons history-buttons-described" : "history-buttons"} role="group" aria-label="Modifiche salvate">
    {(["undo", "redo"] as const).map(direction => {
      const label = direction === "undo" ? "Annulla" : "Ripeti";
      const action = state?.[`${direction}_action`];
      const reason = busy ? "Richiesta in corso" : pending ? "Conferma l'esito dell'ultimo invio" : dirty ? "Salva o annulla la compilazione" : state?.[`${direction}_unavailable`]?.message;
      const description = [action?.label, reason].filter(Boolean).join(" · ") || "Caricamento cronologia";
      const button = <button type="button" className={described ? "button" : "icon-button"}
        disabled={busy || dirty || pending || !state?.[`can_${direction}`]}
        aria-label={`${label}: ${description}`} onClick={() => void store.command(direction).catch(error => store.report(error))}>
        <Icon name={direction} />{described ? label : null}
      </button>;
      if (!described) return <span key={direction} title={`${label}: ${description}`}>{button}</span>;
      return <div key={direction} className="history-button-row">
        {button}
        <span>{action ? <><b>{action.label}</b><small>{formatDateTime(action.created_at)}{direction === "undo" ? " · anche da un'altra pagina" : ""}</small></>
          : <span className="muted">{reason ?? (direction === "undo" ? "Niente da annullare" : "Niente da ripetere")}</span>}</span>
      </div>;
    })}
  </div>;
}
export function HistoryFeedback() {
  const { store, error, notice, stale, busy, pending, toast, state, dirty } = useHistory();
  useEffect(() => {
    if (!toast || busy || error) return;
    const timer = window.setTimeout(() => store.dismiss(), 8000);
    return () => clearTimeout(timer);
  }, [toast, store, busy, error]);
  return <>
    {(error || notice || stale || pending) && <aside className="history-feedback panel-surface" aria-label="Stato cronologia">
      <div role={error || stale ? "alert" : "status"}>
        {stale ? "I dati salvati sono cambiati. La bozza è conservata: rileggi i dati prima di salvarla." : error || notice}
        {stale && error && <p>{error}</p>}
        {pending && <p>L'esito dell'ultimo invio non è confermato. Riprova la stessa richiesta: non verrà eseguita due volte.</p>}
      </div>
      <div className="action-row">
        {pending ? <button type="button" className="secondary-button" disabled={busy} onClick={() => void store.retry().catch(error => store.report(error))}>Riprova richiesta</button>
          : stale ? <button type="button" className="secondary-button" disabled={busy} onClick={() => void store.realign()}>Rileggi i dati conservando la bozza</button>
          : error ? <button type="button" className="secondary-button" disabled={busy} onClick={() => void store.refresh().then(() => store.dismissNotice()).catch(() => undefined)}>Aggiorna cronologia</button> : null}
        {!stale && !pending && <button type="button" className="secondary-button compact-action" onClick={() => store.dismissNotice()}>Chiudi avviso</button>}
      </div>
    </aside>}
    {toast && <div className="undo-toast" role="status">
      <span>{toast.label}</span>
      <button type="button" className="undo-toast-action" disabled={busy || dirty || pending || state?.undo_action?.id !== toast.id || !state.can_undo}
        onClick={() => void store.command("undo", toast.id).catch(error => store.report(error))}>Annulla cancellazione</button>
      <button type="button" className="undo-toast-close" aria-label="Chiudi notifica" onClick={() => store.dismiss()}>×</button>
    </div>}
  </>;
}
function actionHref(action: HistoryAction) {
  const portfolio = action.resources.portfolio_ids[0];
  if (portfolio) return action.kind === "model" ? `/models/${portfolio}` : `/portfolios/real/${portfolio}?tab=transactions`;
  return action.resources.account_ids[0] ? `/accounts/${action.resources.account_ids[0]}` : null;
}
const dayFormat = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long" });
function dayLabel(value: string) {
  const date = new Date(value);
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Oggi";
  if (date.toDateString() === yesterday.toDateString()) return "Ieri";
  return dayFormat.format(date);
}

/** La cronologia nel pannello laterale: in alto Annulla e Ripeti con la
 *  descrizione di cosa fanno, sotto le azioni per giorno, in fondo i limiti e
 *  "Svuota la cronologia". La prossima da annullare è in evidenza. */
export function HistoryPanel({ onClose }: { onClose: () => void }) {
  const { store, state, busy, pending, error } = useHistory();
  const confirm = useConfirm();
  async function clear() {
    if (await confirm({ title: "Svuota cronologia", message: "Eliminare tutte le possibilità di annullare e ripetere? I dati correnti restano invariati.", confirmLabel: "Svuota cronologia", danger: true })) {
      await store.command("clear").catch(error => store.report(error));
    }
  }
  const days: Array<[string, HistoryAction[]]> = [];
  for (const action of state?.actions ?? []) {
    const label = dayLabel(action.created_at);
    const last = days[days.length - 1];
    if (last?.[0] === label) last[1].push(action); else days.push([label, [action]]);
  }
  return <SidePanel title="Cronologia delle modifiche" onClose={onClose} closeLabel="Chiudi cronologia"
    returnFocus={() => document.querySelector<HTMLElement>(".avatar-button")}>
    <div className="card history-undo-box"><HistoryButtons described /></div>
    {error && <p className="error-banner" role="alert">{error}</p>}
    <div className="history-list">
      {days.map(([day, actions]) => <div key={day} className="history-day">
        <span className="label">{day}</span>
        <ol>
          {actions.map(action => <li key={action.id} className={`history-item${action.state === "undone" ? " history-undone" : ""}${state?.undo_action?.id === action.id ? " history-next" : ""}`}>
            <time dateTime={action.created_at}>{formatTime(action.created_at)}</time>
            <strong>{action.label}</strong>
            <span className="history-item-side">
              <Pill tone={action.state === "applied" ? "measured" : "neutral"}>{action.state === "applied" ? "applicata" : "annullata"}</Pill>
              {actionHref(action) && <Link className="link-action" to={actionHref(action)!} aria-label={`Apri ${action.label}`} onClick={onClose}>Apri</Link>}
            </span>
          </li>)}
        </ol>
      </div>)}
    </div>
    {!state?.actions.length && <p className="muted">{state ? "Nessuna modifica nella cronologia." : "Caricamento cronologia…"}</p>}
    <p className="muted small">Fino a {state?.limits.max_actions ?? 100} azioni per {state?.limits.retention_days ?? 30} giorni, condivise fra pagine e dispositivi. Si annulla solo l'ultima applicata e si ripete solo la prima annullata.</p>
    <details className="history-exclusions"><summary>Cosa comprende la cronologia</summary>
      <p>Operazioni dei portafogli reali, conferme d’importazione delle operazioni, movimenti manuali, giroconti e modifiche di modelli e benchmark. Ogni conferma d’importazione è un solo blocco. Un salvataggio del modello è una sola azione.</p>
      <p>Sono esclusi creazione e cancellazione di interi conti, portafogli e modelli; impostazioni dei conti e portafogli reali e cambi di tipo; schede condivise, note, prezzi, cambi, composizioni e relativi import; bozze e allegati delle importazioni; configurazioni di analisi, gruppi e watchlist; utenti, password, backup e ripristino; campi non ancora salvati.</p>
      <p>Le modifiche precedenti all'installazione non sono recuperabili retroattivamente. Puoi annullare un tuo inserimento anche senza permesso di cancellazione. I conflitti bloccano il recupero senza cambiare i dati.</p>
    </details>
    <div className="action-row"><button type="button" className="button" disabled={busy} onClick={() => void store.refresh().catch(() => undefined)}>Aggiorna cronologia</button>
      <button type="button" className="button button-danger" disabled={busy || pending || !state?.actions.length} onClick={() => void clear()}>Svuota cronologia</button></div>
  </SidePanel>;
}
