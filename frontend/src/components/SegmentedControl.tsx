import type { ReactNode } from "react";

interface SegmentedOption {
  value: string;
  label: ReactNode;
  disabled?: boolean;
}

// Toggle a selezione singola (pill). Unico stile per: periodo storico, preset di
// periodo e finestra rolling in Analisi. I chiamati con valori compositi (es. anni,
// coppie valore/unita') mappano a/da una stringa `value`.
interface SegmentedControlProps {
  options: SegmentedOption[];
  value: string;
  onChange: (value: string) => void;
  ariaLabel?: string;
  /** Il binario piccolo, in cifre: periodi di un grafico, il tema nel menu. */
  small?: boolean;
}

export default function SegmentedControl({
  options,
  value,
  onChange,
  ariaLabel,
  small = false
}: SegmentedControlProps) {
  return (
    <div className={small ? "segmented segmented-small" : "segmented"} role="group" aria-label={ariaLabel}>
      {options.map((option) => (
        <button
          type="button"
          key={option.value}
          className={option.value === value ? "active" : undefined}
          disabled={option.disabled}
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
