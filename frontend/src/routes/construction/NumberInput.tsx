import { useEffect, useState, type InputHTMLAttributes } from "react";

import { formatNumber } from "../../lib/format";

const show = (value: number | null | undefined, grouping: boolean) => value == null ? ""
  : grouping ? formatNumber(value, value % 1 ? 2 : 0) : String(value).replace(".", ",");

/** Con le migliaia separate il punto è sempre un separatore; altrimenti vale come virgola. */
const read = (text: string, grouping: boolean): number | null | undefined => {
  const clean = (grouping ? text.trim().replace(/\./g, "") : text.trim()).replace(",", ".");
  if (!clean) return null;
  const value = Number(clean);
  return Number.isFinite(value) ? value : undefined;
};

/**
 * Un campo numerico all'italiana: accetta la virgola, tiene il testo mentre lo
 * scrivi e passa il numero solo quando è leggibile (vuoto = null).
 */
export default function NumberInput({ value, onValue, grouping = false, ...rest }: {
  value: number | null | undefined;
  onValue: (value: number | null) => void;
  /** Con le migliaia separate (il capitale): il testo si riformatta uscendo dal campo. */
  grouping?: boolean;
} & Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange">) {
  const [text, setText] = useState(show(value, grouping));
  useEffect(() => {
    if (read(text, grouping) !== (value ?? null)) setText(show(value, grouping));
    // Il testo si riallinea solo se il valore cambia da fuori.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);
  return <input inputMode="decimal" {...rest} value={text}
    onChange={(event) => {
      setText(event.target.value);
      const next = read(event.target.value, grouping);
      if (next !== undefined) onValue(next);
    }}
    onBlur={(event) => { setText(show(value, grouping)); rest.onBlur?.(event); }} />;
}
