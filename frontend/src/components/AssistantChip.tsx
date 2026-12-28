import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { effectiveAccess, openUntilLabel } from "../lib/assistantAccess";

/** Ogni quanto si ricontrolla un'apertura a tempo: si richiude da sola. */
const TICK_MS = 30_000;

/** Etichetta in testata finché l'accesso dell'assistente è aperto; in pausa sparisce. */
export default function AssistantChip() {
  const { assistantAccess } = useAuth();
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    if (assistantAccess?.state !== "timed") return undefined;
    const timer = window.setInterval(() => setNow(new Date()), TICK_MS);
    return () => window.clearInterval(timer);
  }, [assistantAccess]);

  const state = effectiveAccess(assistantAccess, now);
  if (state === "paused") return null;
  const label = state === "open" ? "aperto" : openUntilLabel(assistantAccess?.open_until ?? "", now);
  return <Link className={`assistant-chip ${state}`} to="/account#assistente"
    title={state === "open" ? "Accesso per l'assistente aperto senza scadenza" : `Accesso per l'assistente aperto ${label}`}>
    <span className="dot" aria-hidden="true" />Assistente · {label}
  </Link>;
}
