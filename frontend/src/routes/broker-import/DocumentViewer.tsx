import { useEffect, useRef } from "react";

import { importDocumentUrl } from "../../api/brokerImports";
import Icon from "../../components/ui/Icon";

/** Il documento aperto accanto alle righe: quale file e, se si sa, a che pagina. */
export interface ViewedDocument { id: string; filename: string; page?: number }

/** "pagina 3" → 3: la posizione di una riga nel PDF da cui viene. */
export function locatorPage(locator: string | undefined): number | undefined {
  const match = /^pagina (\d+)$/.exec(locator ?? "");
  return match ? Number(match[1]) : undefined;
}

export const isPdf = (filename: string) => filename.toLowerCase().endsWith(".pdf");

/**
 * Il PDF di una contabile in un pannello fisso a destra, nel visore del
 * browser. Non è modale: la pagina resta utilizzabile, così si controllano i
 * campi della riga guardando il documento.
 */
export default function DocumentViewer({ document, onClose }: { document: ViewedDocument; onClose: () => void }) {
  const close = useRef<HTMLButtonElement>(null);
  const url = `${importDocumentUrl(document.id)}?inline=true`;
  const src = document.page ? `${url}#page=${document.page}` : url;
  useEffect(() => { close.current?.focus(); }, [document.id]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape" && !event.defaultPrevented && !window.document.querySelector("dialog[open]")) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return <aside className="import-viewer" aria-label={`Documento ${document.filename}`}>
    <div className="import-viewer-head">
      <span className="import-viewer-title"><b title={document.filename}>{document.filename}</b>
        {document.page ? <small>pagina {document.page}</small> : null}</span>
      <a className="button button-small button-quiet" href={src} target="_blank" rel="noopener">
        <Icon name="external" size={13} />Apri in una scheda</a>
      <button ref={close} type="button" className="icon-button" aria-label="Chiudi il documento" onClick={onClose}><Icon name="close" /></button>
    </div>
    {/* key: un altro documento o un'altra pagina ricaricano il visore. */}
    <iframe key={src} className="import-viewer-frame" title={`Contenuto di ${document.filename}`} src={src} />
  </aside>;
}
