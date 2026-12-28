import type { ReactNode } from "react";

/**
 * Rivelazione incrementale condivisa: liste di distribuzione e tabelle
 * aziende/holdings scoprono le voci a blocchi invece di sputare fuori tutto in
 * un colpo (una holding list puo' avere migliaia di righe). Lo stato — quante
 * voci sono visibili — vive nel componente padre; qui c'e' solo il comando.
 */
export default function RevealMoreButton({
  hiddenCount,
  step,
  noun,
  onMore,
  onCollapse,
  collapsible = false,
  detail
}: {
  /** Voci ancora nascoste sotto quelle visibili. */
  hiddenCount: number;
  /** Quante se ne scoprono a ogni click. */
  step: number;
  /** Sostantivo al plurale femminile: "voci", "aziende", "righe". */
  noun: string;
  onMore: () => void;
  onCollapse: () => void;
  /** Vero quando si e' espansi oltre il minimo: allora si puo' ricomprimere. */
  collapsible?: boolean;
  /** Dettaglio extra nell'etichetta "mostra" (es. il peso nascosto). */
  detail?: ReactNode;
}) {
  if (hiddenCount <= 0 && !collapsible) {
    return null;
  }
  return (
    <div className="action-row reveal-more">
      {hiddenCount > 0 ? (
        <button className="secondary-button" type="button" onClick={onMore}>
          Mostra altre {Math.min(step, hiddenCount)} {noun}{" "}
          ({hiddenCount} nascoste{detail ? <> · {detail}</> : null})
        </button>
      ) : null}
      {collapsible ? (
        <button className="secondary-button" type="button" onClick={onCollapse}>
          Comprimi
        </button>
      ) : null}
    </div>
  );
}
