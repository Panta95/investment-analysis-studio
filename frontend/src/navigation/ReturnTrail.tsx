import { ReactNode, createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

import { type Move, type Origin, nextTrail, pageLabel } from "./returnTrail";

const STORAGE_KEY = "return-trail";
/** Dove si clicca per ripartire da capo, non per deviare. */
const FRESH_AREAS = ".app-nav, .section-nav, .brand, .profile-menu";

interface ReturnTrailValue {
  origin: Origin | null;
  /** Da chiamare al clic sul link verso `origin.path`: consuma l'origine e
   *  riporta lo scorrimento dov'era. */
  prepareReturn: () => void;
}

const ReturnTrailContext = createContext<ReturnTrailValue>({ origin: null, prepareReturn: () => {} });

/** Il punto da cui si è arrivati a questa pagina, se ce n'è uno. */
export const useReturnTrail = () => useContext(ReturnTrailContext);

function readStored(): Origin[] {
  try {
    const value = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((item) => typeof item?.path === "string" && typeof item?.pathname === "string") : [];
  } catch { return []; }
}

/** Il titolo e la linguetta della pagina ancora in vista, letti dalla testata. */
function currentLabel(pathname: string): string {
  const title = document.querySelector<HTMLElement>(".page-head h1[data-title]")?.dataset.title;
  const tab = document.querySelector(".tab-bar [aria-current='page']")?.childNodes[0]?.textContent;
  return pageLabel(title, tab, pathname);
}

/**
 * Ricorda da dove si è partiti quando un link porta a un'altra pagina (un
 * avviso del portafoglio che apre la scheda di uno strumento, per esempio): la
 * testata della pagina d'arrivo mostra "Torna a …", che riapre pagina,
 * linguetta e punto di scorrimento di partenza. La navigazione principale
 * azzera il percorso. La pila vive nella scheda del browser (sessionStorage).
 */
export function ReturnTrailProvider({ children }: { children: ReactNode }) {
  const location = useLocation();
  const navigationType = useNavigationType();
  const [trail, setTrail] = useState<Origin[]>(readStored);
  const here = useRef<Origin | null>(null);
  const move = useRef<Move>("other");
  const restore = useRef<number | null>(null);

  // La pagina in vista: etichetta presa al clic che la sta per lasciare,
  // scorrimento tenuto aggiornato.
  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (!here.current) return;
      here.current.label = currentLabel(here.current.pathname);
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(FRESH_AREAS)) move.current = "fresh";
    };
    const onScroll = () => { if (here.current) here.current.scrollY = window.scrollY; };
    document.addEventListener("click", onClick, true);
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("scroll", onScroll);
    };
  }, []);

  useEffect(() => {
    const from = here.current;
    const path = `${location.pathname}${location.search}${location.hash}`;
    if (from && from.pathname !== location.pathname) {
      if (!from.label) from.label = pageLabel(null, null, from.pathname);
      setTrail((current) => {
        const kind = move.current === "other" && navigationType === "REPLACE" ? "replace" : move.current;
        const next = nextTrail(current, { ...from }, location.pathname, kind);
        try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next)); } catch { /* resta in memoria */ }
        return next;
      });
    }
    move.current = "other";
    here.current = { path, pathname: location.pathname, label: "", scrollY: from?.pathname === location.pathname ? from.scrollY : 0 };
    const y = restore.current;
    if (y != null) {
      restore.current = null;
      // La pagina carica i dati dopo il primo disegno: si riprova finché è
      // abbastanza lunga da arrivare al punto, per poco più di un secondo.
      let tries = 0;
      const attempt = () => {
        const reachable = document.documentElement.scrollHeight - window.innerHeight >= y;
        if (reachable || tries >= 15) { window.scrollTo(0, y); return; }
        tries += 1;
        window.setTimeout(attempt, 100);
      };
      window.setTimeout(attempt, 0);
    }
  }, [location.pathname, location.search, location.hash, navigationType]);

  const origin = trail.length ? trail[trail.length - 1] : null;
  const prepareReturn = useCallback(() => {
    if (!origin) return;
    move.current = "return";
    restore.current = origin.scrollY;
  }, [origin]);

  return <ReturnTrailContext.Provider value={{ origin, prepareReturn }}>{children}</ReturnTrailContext.Provider>;
}
