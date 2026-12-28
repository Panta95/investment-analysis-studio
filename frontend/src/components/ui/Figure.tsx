import { formatSignedCurrency, formatSignedPercent, signOf } from "../../lib/format";

/**
 * Una cifra con il segno: verde se positiva, rossa se negativa, sempre con "+" o
 * "−" davanti. Zero e "n.d." restano neutri, senza segno e senza colore.
 */
export function SignedFigure({
  value,
  kind = "currency",
  currency,
  decimals,
  size,
  className = ""
}: {
  value: number | null | undefined;
  kind?: "currency" | "percent";
  currency?: string;
  decimals?: number;
  size?: "hero" | "xl" | "lg";
  className?: string;
}) {
  const text = kind === "percent" ? formatSignedPercent(value, decimals) : formatSignedCurrency(value, currency);
  const tone = signOf(value);
  const classes = ["figure", tone === "neutral" ? "" : tone, size ? `figure-${size}` : "", className].filter(Boolean).join(" ");
  return <span className={classes}>{text}</span>;
}

/** La variazione in percentuale come chip: ▲ o ▼ e il colore del segno. */
export function DeltaChip({
  value,
  decimals = 2,
  big = false,
  title
}: {
  value: number | null | undefined;
  decimals?: number;
  big?: boolean;
  title?: string;
}) {
  const tone = signOf(value);
  return <span className={`chip chip-${tone}${big ? " chip-big" : ""}`} title={title}>
    {formatSignedPercent(value, decimals)}
  </span>;
}
