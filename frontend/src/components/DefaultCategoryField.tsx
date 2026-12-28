import { PORTFOLIO_CATEGORIES } from "../lib/organization";
import type { CategoryId } from "../types/organization";

/** La categoria predefinita della scheda: la stessa scelta in creazione e in
 *  modifica, perché vale ovunque un portafoglio o uno stato non ne indichi
 *  un'altra. La stringa vuota è "da classificare". */
export default function DefaultCategoryField({ value, onChange }: {
  value: CategoryId | "";
  onChange: (value: CategoryId | "") => void;
}) {
  return (
    <label className="field-stack">
      <span>Categoria predefinita</span>
      <select value={value} onChange={(event) => onChange(event.target.value as CategoryId | "")}>
        <option value="">Nessuna (da classificare)</option>
        {PORTFOLIO_CATEGORIES.map((category) => (
          <option key={category.id} value={category.id}>
            {category.label}
          </option>
        ))}
      </select>
      <small>Vale nei portafogli e negli stati che non ne scelgono un’altra.</small>
    </label>
  );
}
