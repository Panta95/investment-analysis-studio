import { useId } from "react";

export default function TextField({
  label,
  value,
  onChange,
  type = "text",
  step,
  max,
  placeholder,
  name,
  error
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
  step?: string;
  /** Limite superiore del selettore: su una data serve a non far scegliere il
   *  futuro, che il backend rifiuta comunque. Meglio un calendario che non
   *  offre il giorno sbagliato di un errore dopo aver compilato il resto. */
  max?: string;
  placeholder?: string;
  name?: string;
  error?: string;
}) {
  const id = useId();
  return (
    <label className="field-stack compact-field">
      <span>{label}</span>
      <input
        name={name}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        type={type}
        step={step}
        max={max}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
      {error ? <small id={`${id}-error`} className="field-error">{error}</small> : null}
    </label>
  );
}
