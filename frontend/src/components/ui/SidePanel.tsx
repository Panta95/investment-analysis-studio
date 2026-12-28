import { useId, useLayoutEffect, useRef, type ReactNode } from "react";

import Icon from "./Icon";

const FOCUSABLE = "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex]:not([tabindex='-1'])";

/**
 * Il pannello laterale: un modulo che si apre solo quando serve (nuova
 * operazione, giroconto, correzione di un addebito, cronologia), sopra la
 * pagina e a destra. È un <dialog> modale: il focus resta dentro, Esc chiude e
 * alla chiusura torna al comando che lo ha aperto.
 */
export default function SidePanel({ title, onClose, children, footer, closeLabel = "Chiudi", wide = false, returnFocus, focusField = false }: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  /** I pulsanti del modulo, fermi in fondo mentre il corpo scorre. */
  footer?: ReactNode;
  closeLabel?: string;
  wide?: boolean;
  /** Dove torna il focus se il comando che ha aperto il pannello non c'è più
   *  (una voce di un menu ormai chiuso). */
  returnFocus?: () => HTMLElement | null;
  /** Un modulo da compilare: il cursore parte dal primo campo, non dal
   *  pulsante di chiusura. */
  focusField?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const fallback = useRef(returnFocus);
  useLayoutEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const node = dialog.current!;
    node.showModal();
    if (focusField) node.querySelector<HTMLElement>(".side-panel-body :is(input, select, textarea):not(:disabled)")?.focus();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      node.close();
      document.body.style.overflow = overflow;
      requestAnimationFrame(() => {
        if (opener && opener !== document.body && opener.isConnected && opener.getClientRects().length) opener.focus();
        else fallback.current?.()?.focus();
      });
    };
  }, []);
  return <dialog ref={dialog} className={`side-panel${wide ? " side-panel-wide" : ""}`} aria-labelledby={titleId}
    onCancel={(event) => { event.preventDefault(); onClose(); }}
    onKeyDown={(event) => {
      // Il focus gira dentro il pannello: dall'ultimo comando torna al primo e
      // viceversa, invece di uscire verso il browser.
      if (event.key !== "Tab") return;
      const focusable = [...event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)]
        .filter((node) => node.getClientRects().length);
      if (!focusable.length) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }}
    onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="side-panel-inner">
      <header className="side-panel-bar">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="icon-button" aria-label={closeLabel} title={closeLabel} onClick={onClose}><Icon name="close" /></button>
      </header>
      <div className="side-panel-body">{children}</div>
      {footer ? <footer className="side-panel-footer">{footer}</footer> : null}
    </div>
  </dialog>;
}

/** In fondo a un modulo del pannello: il pulsante che conferma, eventuali altri, Annulla. */
export function PanelFormActions({ submit, disabled = false, onCancel, children }: {
  submit: ReactNode;
  disabled?: boolean;
  onCancel: () => void;
  /** Comandi in più, fra la conferma e Annulla. */
  children?: ReactNode;
}) {
  return <div className="panel-form-actions">
    <button className="button button-primary" type="submit" disabled={disabled}>{submit}</button>
    {children}
    <button className="button button-quiet" type="button" onClick={onCancel}>Annulla</button>
  </div>;
}
