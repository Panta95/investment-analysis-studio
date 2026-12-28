import { useId, useLayoutEffect, useRef } from "react";
import { useAuth } from "../auth/AuthContext";
import { getTopic, type GuideTopicId } from "./catalog";
import { GuideLink, GuideNewTabContext } from "./GuideLink";

export default function GuidePanel({ topicId, opener, onClose }: { topicId: GuideTopicId; opener: HTMLElement; onClose: () => void }) {
  const { isAdmin } = useAuth();
  const topic = getTopic(topicId)!;
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const node = dialog.current!;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    node.showModal();
    closeButton.current?.focus();
    return () => {
      node.close();
      document.body.style.overflow = overflow;
      if (opener.isConnected && opener.getClientRects().length) opener.focus();
    };
  }, [opener]);
  return <dialog ref={dialog} className="guide-dialog" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onKeyDown={event => {
      if (event.key !== "Tab") return;
      const controls = [...event.currentTarget.querySelectorAll<HTMLElement>("button:not(:disabled), a[href], summary, [tabindex='0']")]
        .filter(element => element.getClientRects().length > 0);
      const first = controls[0];
      const last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault(); last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault(); first?.focus();
      }
    }}>
    <GuideNewTabContext.Provider value={true}>
      <header className="guide-dialog-header">
        <div><span className="eyebrow">Guida pratica</span><h2 id={titleId}>{topic.title}</h2></div>
        <button ref={closeButton} type="button" className="secondary-button" onClick={onClose}>Chiudi guida</button>
      </header>
      <div className="guide-prose"><p className="guide-description">{topic.description}</p>{topic.content(isAdmin)}</div>
      <footer className="guide-dialog-footer">
        <GuideLink to={`/guide#${topic.id}`}>Apri nel manuale completo</GuideLink>
        <p>I collegamenti si aprono in una nuova scheda. La compilazione rimane nella schermata di partenza.</p>
      </footer>
    </GuideNewTabContext.Provider>
  </dialog>;
}
