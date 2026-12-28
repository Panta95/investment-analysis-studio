import { ReactNode, createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { markVersionSeen } from "../api/auth";
import { useAuth } from "../auth/AuthContext";
import { type ChangelogEntry, compareVersions, entriesSince, inlineParts } from "../lib/changelog";
import { formatDate } from "../lib/format";

/** Il registro pesa: entra nel bundle principale solo quando c'è da mostrarlo. */
const loadEntries = () => import("../lib/changelogEntries").then((module) => module.default);
/** Oltre queste versioni il dialogo diventerebbe un registro: le altre restano contate. */
const MAX_SHOWN = 5;
/** I coriandoli dell'apertura: posizione, ritardo, colore e giro di ciascuno. */
const CONFETTI = Array.from({ length: 22 }, (_, index) => ({
  left: `${(index * 37) % 100}%`,
  delay: `${(index % 7) * 0.09}s`,
  color: `var(--chart-${(index % 5) + 1})`,
  spin: `${index % 2 ? "" : "-"}${200 + (index % 4) * 90}deg`,
  drift: `${((index % 5) - 2) * 14}px`
}));

interface Shown {
  entries: ChangelogEntry[];
  /** Più vecchie di quelle mostrate, comprese nell'aggiornamento. */
  hidden: number;
  /** Aperto dall'aggiornamento (alla chiusura si registra) o dal menu. */
  fresh: boolean;
}

const WhatsNewContext = createContext<() => void>(() => {});

/** Apre le novità delle ultime versioni, per rileggerle dal menu del profilo. */
export const useWhatsNew = () => useContext(WhatsNewContext);

/**
 * Le novità della versione, una volta per utente: alla prima apertura dopo un
 * aggiornamento il dialogo elenca le versioni uscite dall'ultima vista. Chi
 * entra per la prima volta non ha niente da recuperare: si registra in silenzio.
 * Conta chi ha fatto login, non la persona gestita per cui sta lavorando.
 */
export function WhatsNewProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const [shown, setShown] = useState<Shown | null>(null);
  const handled = useRef<string | null>(null);

  useEffect(() => {
    if (!user || handled.current === user.id) return;
    handled.current = user.id;
    const seen = user.last_seen_version;
    if (!seen) { void markVersionSeen().catch(() => {}); return; }
    if (compareVersions(seen, __APP_VERSION__) >= 0) return;
    void loadEntries().then((entries) => {
      const fresh = entriesSince(entries, seen, __APP_VERSION__);
      if (!fresh.length) { void markVersionSeen().catch(() => {}); return; }
      setShown({ entries: fresh.slice(0, MAX_SHOWN), hidden: Math.max(0, fresh.length - MAX_SHOWN), fresh: true });
    }).catch(() => { /* riprova alla prossima apertura */ });
  }, [user]);

  const open = useCallback(() => {
    void loadEntries().then((entries) => {
      const latest = entries.filter((entry) => compareVersions(entry.version, __APP_VERSION__) <= 0);
      setShown({ entries: latest.slice(0, MAX_SHOWN), hidden: 0, fresh: false });
    }).catch(() => {});
  }, []);

  const close = () => {
    // Se la registrazione non riesce, il dialogo torna alla prossima apertura.
    if (shown?.fresh) void markVersionSeen().catch(() => {});
    setShown(null);
  };

  return <WhatsNewContext.Provider value={open}>
    {children}
    {shown ? <WhatsNewDialog shown={shown} onClose={close} /> : null}
  </WhatsNewContext.Provider>;
}

function WhatsNewDialog({ shown, onClose }: { shown: Shown; onClose: () => void }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const [latest, ...older] = shown.entries;

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialog.showModal();
    closeRef.current?.focus();
    return () => {
      dialog.close();
      document.body.style.overflow = previousOverflow;
      if (opener?.isConnected) opener.focus();
    };
  }, []);

  if (!latest) return null;
  const count = shown.entries.length + shown.hidden;
  const title = shown.fresh && count > 1
    ? `L'app è passata alla versione ${latest.version}`
    : `Novità della versione ${latest.version}`;

  return <dialog ref={dialogRef} className="whats-new" aria-modal="true" aria-labelledby={titleId}
    onCancel={(event) => { event.preventDefault(); onClose(); }}
    onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="whats-new-inner">
      <header className="whats-new-head">
        {shown.fresh ? <div className="whats-new-confetti" aria-hidden="true">
          {CONFETTI.map((piece, index) => <i key={index} style={{
            left: piece.left, background: piece.color, animationDelay: piece.delay,
            ["--spin" as string]: piece.spin, ["--drift" as string]: piece.drift
          }} />)}
        </div> : null}
        <span className="whats-new-badge">{shown.fresh ? "Aggiornamento" : "Novità"}</span>
        <h2 id={titleId}>{title}</h2>
        <p className="muted">
          {latest.date ? <>Uscita il {formatDate(latest.date)}</> : null}
          {shown.fresh && count > 1 ? <> · {count} versioni dall'ultima visita</> : null}
        </p>
      </header>
      <div className="whats-new-body">
        <Release entry={latest} />
        {older.map((entry) => <details key={entry.version} className="whats-new-older">
          <summary><strong>{entry.version}</strong>{entry.date ? <span className="muted"> · {formatDate(entry.date)}</span> : null}
            {entry.summary ? <span className="whats-new-older-summary"><Inline text={entry.summary} /></span> : null}</summary>
          <Release entry={entry} withSummary={false} />
        </details>)}
        {shown.hidden ? <p className="small muted">E {shown.hidden === 1 ? "un'altra versione meno recente" : `altre ${shown.hidden} versioni meno recenti`}.</p> : null}
      </div>
      <footer className="whats-new-foot">
        <span className="small muted">Le ritrovi nel menu del profilo, alla voce Novità.</span>
        <button ref={closeRef} type="button" className="button button-primary" onClick={onClose}>Ho capito</button>
      </footer>
    </div>
  </dialog>;
}

function Release({ entry, withSummary = true }: { entry: ChangelogEntry; withSummary?: boolean }) {
  return <section className="whats-new-release">
    {withSummary && entry.summary ? <p className="whats-new-summary"><Inline text={entry.summary} /></p> : null}
    {entry.bullets.length ? <ul>{entry.bullets.map((text, index) => <li key={index}><Inline text={text} /></li>)}</ul> : null}
  </section>;
}

function Inline({ text }: { text: string }) {
  return <>{inlineParts(text).map((part, index) => part.kind === "strong" ? <strong key={index}>{part.text}</strong>
    : part.kind === "code" ? <code key={index}>{part.text}</code> : <span key={index}>{part.text}</span>)}</>;
}
