import { useId } from "react";

import { FieldSpec, isEmptyValue } from "./fields";

/**
 * Un campo del nuovo strumento con la sua fonte accanto all'etichetta
 * ("Morningstar", "a mano", "facoltativo"). Vuoto e atteso, è in ambra.
 */
export default function SourcedField({ field, value, source, disabled, onChange }: {
  field: FieldSpec;
  value: string;
  /** L'etichetta della fonte del valore, se ne ha uno. */
  source?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const id = useId();
  const empty = isEmptyValue(value);
  const missing = empty && field.need === "expected";
  const tag = !empty ? source ?? ""
    : missing ? "da completare"
    : field.need === "later" ? field.note ?? ""
    : field.readOnly ? "n.d." : "facoltativo";
  const note = field.need === "later" ? null : field.note;
  const long = field.wide && (field.key === "description" || field.key === "notes");
  const className = `field-stack sourced-field${missing ? " is-missing" : ""}${field.wide ? " is-wide" : ""}`;
  return <div className={className}>
    <div className="field-label-row">
      <label htmlFor={id}>{field.label}</label>
      {tag ? <em className="field-source" id={`${id}-source`}>{tag}</em> : null}
    </div>
    {field.input === "select" ? <select id={id} aria-describedby={tag ? `${id}-source` : undefined} value={value} disabled={disabled || field.readOnly}
      onChange={(event) => onChange(event.target.value)}>
      {field.options?.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
    </select>
      : long ? <textarea id={id} aria-describedby={tag ? `${id}-source` : undefined} value={value} disabled={disabled} rows={3} onChange={(event) => onChange(event.target.value)} />
      : <input id={id} aria-describedby={tag ? `${id}-source` : undefined} value={value} readOnly={field.readOnly} disabled={disabled}
        type={field.input === "date" ? "date" : field.input === "number" ? "number" : "text"}
        step={field.step} className={field.input === "number" ? "figure" : undefined}
        onChange={(event) => onChange(event.target.value)} />}
    {note ? <small>{note}</small> : null}
  </div>;
}
