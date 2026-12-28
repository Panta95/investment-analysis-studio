import { createContext, useContext, type ReactNode } from "react";
import { Link } from "react-router-dom";

export const GuideNewTabContext = createContext(false);

/** Nel pannello nessun collegamento deve sostituire la pagina in compilazione. */
export function GuideLink({ to, children }: { to: string; children: ReactNode }) {
  const newTab = useContext(GuideNewTabContext);
  return <Link to={to} target={newTab ? "_blank" : undefined} rel={newTab ? "noopener noreferrer" : undefined}>
    {children}{newTab && <><span aria-hidden="true"> ↗</span><span className="sr-only"> (nuova scheda)</span></>}
  </Link>;
}
