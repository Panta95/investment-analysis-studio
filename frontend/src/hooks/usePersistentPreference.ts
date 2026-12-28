import { useCallback, useSyncExternalStore } from "react";

const EVENT = "persistent-preference-changed";
// Senza storage (navigazione privata, dati bloccati) la scelta vale finche' la
// pagina resta aperta: si tiene qui, e chi legge la trova lo stesso.
const memory = new Map<string, string | null>();

function subscribe(listener: () => void) {
  window.addEventListener(EVENT, listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener(EVENT, listener);
    window.removeEventListener("storage", listener);
  };
}

function readRaw(key: string): string | null {
  if (memory.has(key)) return memory.get(key)!;
  try { return window.localStorage.getItem(key); } catch { return null; }
}

/**
 * Una preferenza di chi guarda, ricordata dal browser: una comodita', non un dato.
 * Tutti i componenti con la stessa chiave vedono lo stesso valore, e un cambio in
 * un'altra scheda del browser arriva anche qui. `serialize` che restituisce null
 * dimentica la scelta, e torna a valere il predefinito di `parse`.
 */
export function usePersistentPreference<T>(
  key: string,
  parse: (raw: string | null) => T,
  serialize: (value: T) => string | null = String
) {
  const raw = useSyncExternalStore(subscribe, () => readRaw(key));
  const value = parse(raw);
  const remember = useCallback((next: T) => {
    const text = serialize(next);
    try {
      if (text == null) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, text);
      memory.delete(key);
    } catch { memory.set(key, text); }
    window.dispatchEvent(new Event(EVENT));
  }, [key, serialize]);
  return [value, remember] as const;
}
