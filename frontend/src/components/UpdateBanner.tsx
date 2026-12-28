import { useEffect, useState } from "react";

import Icon from "./ui/Icon";

/** Evento del battito di presenza: il server risponde con un'altra versione. */
export const APP_UPDATED = "app-updated";

/**
 * La fascia che segnala un aggiornamento installato mentre la pagina era
 * aperta: la pagina ha in memoria il bundle vecchio, e il primo cambio di
 * pagina chiederebbe file che non ci sono più. Non ricarica da sola, per non
 * perdere un modulo compilato a metà: ricarica chi legge, quando vuole.
 */
export default function UpdateBanner() {
  const [version, setVersion] = useState<string | null>(null);
  useEffect(() => {
    const onUpdate = (event: Event) => setVersion((event as CustomEvent<string>).detail);
    window.addEventListener(APP_UPDATED, onUpdate);
    return () => window.removeEventListener(APP_UPDATED, onUpdate);
  }, []);
  if (!version) return null;
  return <div className="update-banner full-bleed" role="status">
    <Icon name="refresh" />
    <span>È disponibile la versione <strong>{version}</strong> dell'app: ricarica la pagina per usarla.</span>
    <button type="button" className="button button-primary button-small" onClick={() => window.location.reload()}>Ricarica</button>
    <button type="button" className="button button-quiet button-small" onClick={() => setVersion(null)}>Più tardi</button>
  </div>;
}
