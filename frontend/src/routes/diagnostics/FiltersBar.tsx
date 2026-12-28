import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { CATEGORIES, LEVELS, PERIODS, PROVIDERS, type DiagnosticsFilters } from "./model";

/** I filtri in una riga, condivisi da Problemi e Registro eventi. */
export function FiltersBar({ filters, onChange }: {
  filters: DiagnosticsFilters;
  onChange: (changes: Partial<DiagnosticsFilters>) => void;
}) {
  return <div className="diag-filters">
    <SegmentedControl small ariaLabel="Periodo" options={PERIODS} value={filters.period} onChange={(period) => onChange({ period })} />
    <select aria-label="Gravità" value={filters.level} onChange={(event) => onChange({ level: event.target.value })}>
      <option value="">Tutte le gravità</option>
      {LEVELS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
    </select>
    <select aria-label="Categoria" value={filters.category} onChange={(event) => onChange({ category: event.target.value })}>
      <option value="">Tutte le categorie</option>
      {Object.entries(CATEGORIES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select>
    <select aria-label="Provider" value={filters.provider} onChange={(event) => onChange({ provider: event.target.value })}>
      <option value="">Tutti i provider</option>
      {Object.entries(PROVIDERS).filter(([value]) => value !== "simpletools").map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select>
    <label className="diag-search">
      <Icon name="search" size={14} />
      <input aria-label="Richiesta o operazione" value={filters.reference} maxLength={80} spellCheck={false}
        placeholder="Identificativo di richiesta o operazione" onChange={(event) => onChange({ reference: event.target.value })} />
    </label>
  </div>;
}
