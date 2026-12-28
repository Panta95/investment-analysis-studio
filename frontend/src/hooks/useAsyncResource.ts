import { useEffect, useState, type DependencyList } from "react";
import { errorMessage } from "../lib/format";

/**
 * Un dato caricato dal server e ricaricato quando cambiano le dipendenze.
 *
 * Una risposta arrivata dopo un cambio delle dipendenze, o dopo lo smontaggio,
 * viene scartata: non può sovrascrivere quella più recente. Senza `load` (null)
 * non si carica niente e il dato torna vuoto. Durante il ricaricamento resta
 * visibile il dato precedente; dopo un errore resta anche lui, salvo
 * `clearOnError`.
 */
export function useAsyncResource<T>(
  load: (() => Promise<T>) | null,
  deps: DependencyList,
  { clearOnError = false } = {}
) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!load) {
      setData(null);
      setLoading(false);
      setError("");
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError("");
    load()
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((cause) => {
        if (cancelled) return;
        setError(errorMessage(cause));
        if (clearOnError) setData(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // Le dipendenze sono quelle del chiamante: `load` cambia a ogni render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { data, loading, error };
}
