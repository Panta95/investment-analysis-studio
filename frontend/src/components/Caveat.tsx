import type { ReactNode } from "react";

/**
 * Un'annotazione a margine, tenuta da una riga verticale.
 *
 * Questa app si rifiuta di mentire sui numeri: dice "almeno il 43%", dice "n.d." invece
 * di zero, avvisa quando la somma non basta. Era la cosa che la distingue, e a schermo
 * era la meno visibile: paragrafi grigi in coda ai pannelli, dopo il grafico.
 *
 * Due registri, e uno solo di essi grida:
 * - `limit`: il numero accanto **ha un limite** (e' un minimo, e' una stima, manca un
 *   dato). Riga ambra. E' la stessa ambra ovunque, cosi' si impara a riconoscerla.
 * - `note` (predefinito): non c'e' niente che non va, si sta solo spiegando come si
 *   legge. Riga grigia, voce bassa.
 */
export default function Caveat({
  kind = "note",
  label,
  children
}: {
  kind?: "note" | "limit";
  /** Due parole, non una frase: e' l'etichetta incisa accanto alla riga. */
  label?: string;
  children: ReactNode;
}) {
  const isLimit = kind === "limit";
  return (
    <div className={isLimit ? "caveat caveat-limit" : "caveat"}>
      <span className="caveat-label">{label ?? (isLimit ? "Riserva" : "Come si legge")}</span>
      <div>{children}</div>
    </div>
  );
}
