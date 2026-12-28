/**
 * Copia un testo negli appunti.
 *
 * `navigator.clipboard` esiste solo in un contesto sicuro (HTTPS o localhost):
 * l'app sul Raspberry si apre in `http://IP:8000`, dove manca. Lì si ripiega
 * su un campo nascosto ed `execCommand("copy")`, deprecato ma ancora
 * supportato dai browser. Va chiamata dentro il clic, senza attese prima.
 * Restituisce `false` se nessuna delle due strade riesce.
 */
export async function copyText(text: string): Promise<boolean> {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Permesso negato: si prova il ripiego.
    }
  }
  return copyWithSelection(text);
}

function copyWithSelection(text: string): boolean {
  const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  // Dentro un dialogo modale il resto della pagina è inerte: il campo va nel dialogo.
  const host = previous?.closest("dialog") ?? document.body;
  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.setAttribute("aria-hidden", "true");
  field.style.position = "fixed";
  field.style.top = "0";
  field.style.left = "-9999px";
  field.style.opacity = "0";
  host.appendChild(field);
  try {
    field.focus({ preventScroll: true });
    field.select();
    field.setSelectionRange(0, text.length);
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    field.remove();
    previous?.focus({ preventScroll: true });
  }
}
