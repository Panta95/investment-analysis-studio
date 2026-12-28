/**
 * La pila dei punti di partenza per "Torna a …": logica pura, senza React, per
 * poterla provare da sola. Una voce nasce quando si cambia pagina (il percorso,
 * non solo la linguetta, che sta già nell'URL); si consuma tornandoci.
 */

export interface Origin {
  /** Percorso completo da riaprire: pathname, query (linguetta) e hash. */
  path: string;
  pathname: string;
  label: string;
  scrollY: number;
}

export const MAX_TRAIL = 5;

export type Move =
  /** Navigazione principale, sezioni, menu del profilo: si riparte da capo. */
  | "fresh"
  /** Il clic su "Torna a …": la pagina lasciata non diventa un'altra origine. */
  | "return"
  /** Un reindirizzamento (navigazione che sostituisce): la pagina lasciata non
   *  è mai stata una tappa, come "/" che diventa "/wealth". */
  | "replace"
  | "other";

export function nextTrail(trail: Origin[], from: Origin | null, toPathname: string, move: Move): Origin[] {
  if (move === "fresh") return [];
  if (!from || from.pathname === toPathname) return trail;
  const top = trail[trail.length - 1];
  // Tornati alla pagina d'origine per un'altra strada (link, indietro del browser).
  if (top && top.pathname === toPathname) return trail.slice(0, -1);
  if (move === "return" || move === "replace") return trail;
  const kept = trail.filter((item) => item.pathname !== from.pathname && item.pathname !== toPathname);
  return [...kept, from].slice(-MAX_TRAIL);
}

const SECTIONS: [string, string][] = [
  ["/wealth", "Panoramica"],
  ["/portfolios", "Portafogli"],
  ["/accounts", "Conti e intermediari"],
  ["/groups", "Gruppi"],
  ["/tax", "Fiscalità"],
  ["/plan", "Piano"],
  ["/instruments", "Strumenti"],
  ["/analysis", "Analisi"],
  ["/models", "Modelli"],
  ["/guide", "Guida"],
  ["/account", "Il tuo profilo"],
  ["/automation", "Automazioni"],
  ["/diagnostics", "Diagnostica"],
  ["/users", "Utenti e profili"]
];

/** Il nome della sezione, quando la pagina non ha dato il suo titolo. */
function sectionLabel(pathname: string): string {
  const match = SECTIONS.find(([base]) => pathname === base || pathname.startsWith(`${base}/`));
  return match ? match[1] : "pagina precedente";
}

/** "Portafoglio Fineco · Movimenti": titolo della pagina e linguetta aperta. */
export function pageLabel(title: string | null | undefined, tab: string | null | undefined, pathname: string): string {
  const head = title?.trim() || sectionLabel(pathname);
  const sub = tab?.trim();
  return sub && sub !== head ? `${head} · ${sub}` : head;
}
