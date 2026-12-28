/** Che cosa si sta aggiornando adesso.
 *
 * Sta qui e non nell'hook perché è aritmetica su due liste: l'hook porta con sé
 * React e il client HTTP, e per provare una funzione che sceglie una stringa in
 * un array non serve né l'uno né l'altro. Prende la forma minima che le occorre,
 * così chiamarla non obbliga a costruire uno stato intero.
 */
export function inFlightLabel(state: {
  labels: string[];
  results: unknown[];
}): string {
  // La voce dopo l'ultima finita, non l'ultima finita: il banner contava la
  // riga in corso (`fatte + 1`) e la nominava con quella già conclusa, così su
  // dodici ETF si leggeva "3 di 12 — VWCE" mentre VWCE era finito e stava
  // scaricando un altro. Vuoto quando i nomi non sono ancora arrivati, o quando
  // l'ultima è finita e si aspetta la riga di chiusura.
  return state.labels[state.results.length] ?? "";
}
