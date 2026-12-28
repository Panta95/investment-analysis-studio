/** Dove si ricorda se un riquadro è aperto: per utente, pagina e riquadro.
 *  Due persone sullo stesso browser non si passano le preferenze. */
export function panelStorageKey(userId: string | null | undefined, pathname: string, panelId: string) {
  return `panel:${userId ?? "anonymous"}:${pathname}:${panelId}`;
}

/** Dove si ricorda l'altezza scelta per un elenco che scorre. */
export function scrollStorageKey(userId: string | null | undefined, pathname: string, scope: string, scopeId: string | undefined, name: string) {
  return `panel-height:${userId ?? "anonymous"}:${pathname}:${scope}:${scopeId ?? ""}:${name}`;
}
