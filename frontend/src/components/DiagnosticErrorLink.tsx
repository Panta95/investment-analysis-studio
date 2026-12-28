import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { DIAGNOSTIC_ERROR_EVENT } from "../api/http";

/** Only mounted for administrators; keeps financial screens free of stack traces. */
export default function DiagnosticErrorLink() {
  const [reference, setReference] = useState<string | null>(null);
  const location = useLocation();
  useEffect(() => { setReference(null); }, [location.pathname]);
  useEffect(() => {
    const onError = (event: Event) => setReference((event as CustomEvent<string>).detail);
    window.addEventListener(DIAGNOSTIC_ERROR_EVENT, onError);
    return () => window.removeEventListener(DIAGNOSTIC_ERROR_EVENT, onError);
  }, []);
  if (!reference || location.pathname === "/diagnostics") return null;
  return <aside className="diagnostic-error-link action-row" aria-live="polite">
    <Link to={`/diagnostics?reference=${encodeURIComponent(reference)}`}>Apri la diagnostica dell’ultima operazione non riuscita</Link>
    <button className="secondary-button" onClick={() => setReference(null)} aria-label="Nascondi collegamento diagnostica">Chiudi</button>
  </aside>;
}
