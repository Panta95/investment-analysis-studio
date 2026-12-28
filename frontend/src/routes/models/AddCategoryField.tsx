import { PORTFOLIO_CATEGORIES } from "../../lib/organization";

type Category = (typeof PORTFOLIO_CATEGORIES)[number];

/** Sotto la tabella di un modello: le categorie non ancora usate, da aggiungere. */
export default function AddCategoryField({ unused, onAdd }: { unused: Category[]; onAdd: (id: string) => void }) {
  if (!unused.length) return null;
  return <label className="field-stack compact-field add-category">
    <span>Aggiungi categoria</span>
    <select aria-label="Aggiungi categoria" value="" onChange={(event) => { if (event.target.value) onAdd(event.target.value); }}>
      <option value="">Scegli una categoria…</option>
      {unused.map((category) => <option value={category.id} key={category.id}>{category.label}</option>)}
    </select>
  </label>;
}
