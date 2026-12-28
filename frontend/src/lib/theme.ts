/**
 * Chiaro, scuro, o quello che vuole il sistema.
 *
 * Tre stati e non due, perché "Auto" è la risposta giusta il 90% delle volte: chi tiene
 * il computer in scuro non deve chiedere alla app di adeguarsi, e chi non ha una
 * preferenza non deve nemmeno sapere che esiste un interruttore. La scelta esplicita,
 * quando c'è, vince sempre — anche se il sistema cambia idea.
 *
 * Il tema si applica stampando `data-theme` sull'<html>: il CSS fa tutto il resto, e
 * nessun componente sa di che colore sia niente.
 */

export type ThemeChoice = "auto" | "light" | "dark";

/** Lo stesso nome è ripetuto nello script anti-sfarfallio in index.html: se cambia
 *  qui, cambialo anche lì, o la app si aprirà nel tema sbagliato per un istante. */
const STORAGE_KEY = "analisi-tema";

export function readTheme(): ThemeChoice {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved === "light" || saved === "dark" ? saved : "auto";
  } catch {
    // Modalità privata, storage pieno, cookie bloccati: il tema non è un dato per cui
    // valga la pena rompere la app. Si torna al sistema.
    return "auto";
  }
}

export function applyTheme(choice: ThemeChoice): void {
  const resolved = choice === "auto" ? systemTheme() : choice;
  document.documentElement.dataset.theme = resolved;

  try {
    if (choice === "auto") {
      localStorage.removeItem(STORAGE_KEY);
    } else {
      localStorage.setItem(STORAGE_KEY, choice);
    }
  } catch {
    // Il tema resta applicato per questa sessione: semplicemente non si ricorda.
  }
}

function systemTheme(): "light" | "dark" {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/**
 * Con "Auto", seguire il sistema anche *mentre* la app è aperta: il computer passa allo
 * scuro al tramonto, e la app passa con lui. Restituisce la funzione per smettere.
 */
export function watchSystemTheme(onChange: () => void): () => void {
  const query = window.matchMedia?.("(prefers-color-scheme: dark)");
  if (!query) return () => {};
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}
